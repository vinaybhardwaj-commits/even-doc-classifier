import os, sys, types, datetime
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "classifier"))
import pytest
import aws_federation as F

EXP = lambda m: datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=m)


class FakeSTS:
    def __init__(self, minutes=60): self.calls = []; self.minutes = minutes
    def assume_role_with_web_identity(self, **kw):
        self.calls.append(kw)
        return {"Credentials": {"AccessKeyId": f"AK{len(self.calls)}", "SecretAccessKey": "SK", "SessionToken": "TOK", "Expiration": EXP(self.minutes)}}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    F._cache.clear(); monkeypatch.delenv(F.AUTH_ENV, raising=False)


def test_assume_role_exchange_params():
    sts = FakeSTS(); m = F.assume_role("arn:role", "JWT", "page-classifier", "ap-south-1", sts)
    assert sts.calls[0]["RoleArn"] == "arn:role" and sts.calls[0]["WebIdentityToken"] == "JWT" and sts.calls[0]["RoleSessionName"] == "page-classifier"
    assert m["access_key"] == "AK1" and m["token"] == "TOK" and m["expiry_time"]


def test_mint_id_token_impersonates_with_audience_and_email(monkeypatch):
    seen = {}
    google = types.ModuleType("google"); ga = types.ModuleType("google.auth"); ic = types.ModuleType("google.auth.impersonated_credentials")
    tr = types.ModuleType("google.auth.transport"); rq = types.ModuleType("google.auth.transport.requests"); rq.Request = lambda: "REQ"
    ga.default = lambda scopes=None: ("SRC", "proj")
    class Cred:
        def __init__(self, source_credentials, target_principal, target_scopes): seen.update(src=source_credentials, sa=target_principal)
    class IDC:
        token = None
        def __init__(self, target, target_audience, include_email): seen.update(aud=target_audience, email=include_email)
        def refresh(self, req): self.token = "GOOGLE-ID-TOKEN"
    ic.Credentials = Cred; ic.IDTokenCredentials = IDC
    ga.impersonated_credentials = ic; ga.transport = tr; tr.requests = rq; google.auth = ga
    for k, v in {"google": google, "google.auth": ga, "google.auth.impersonated_credentials": ic, "google.auth.transport": tr, "google.auth.transport.requests": rq}.items(): monkeypatch.setitem(sys.modules, k, v)
    assert F.mint_id_token(env={}) == "GOOGLE-ID-TOKEN"
    assert seen == {"src": "SRC", "sa": "aws-access@even-prod.iam.gserviceaccount.com", "aud": "588427270277", "email": True}


def test_session_refreshes_credentials_before_expiry():
    pytest.importorskip("boto3")
    sts = FakeSTS(minutes=1)   # inside botocore's refresh window -> every read re-mints + re-assumes
    mints = []
    s = F.get_bedrock_session(mint=lambda env=None: mints.append(1) or "JWT", sts_client=sts)
    c = s.get_credentials().get_frozen_credentials(); assert c.access_key.startswith("AK") and len(sts.calls) >= 2 and len(mints) == len(sts.calls)
    first = len(sts.calls); s.get_credentials().get_frozen_credentials(); assert len(sts.calls) > first
    assert {x["RoleArn"] for x in sts.calls} == {"arn:aws:iam::782595373278:role/GCPBedrockRole"} and s.region_name == "ap-south-1"


def test_session_long_lived_not_refetched():
    pytest.importorskip("boto3")
    sts = FakeSTS(minutes=60)
    s = F.get_bedrock_session(mint=lambda env=None: "JWT", sts_client=sts)
    for _ in range(3): s.get_credentials().get_frozen_credentials()
    assert len(sts.calls) == 1


def test_s3_session_uses_access_role():
    pytest.importorskip("boto3")
    sts = FakeSTS(); F.get_s3_session(mint=lambda env=None: "J", sts_client=sts)
    assert sts.calls[0]["RoleArn"].endswith("role/GCPAccessRole")


def test_profile_mode_is_boto3_profile(monkeypatch):
    seen = []
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(Session=lambda **k: seen.append(k) or "S"))
    assert F.session(profile_name="bedrock") == "S" and F.session(profile_name="x", region_name="r") == "S"
    assert seen == [{"profile_name": "bedrock"}, {"profile_name": "x", "region_name": "r"}]


def test_oidc_mode_routes_and_maps_session_name(monkeypatch):
    monkeypatch.setenv(F.AUTH_ENV, "oidc"); got = []
    monkeypatch.setattr(F, "get_bedrock_session", lambda region=None, session_name=None, **k: got.append((region, session_name)) or "O")
    assert F.session(profile_name="bedrock") == "O" and F.session(profile_name="form-novelty") == "O" and F.session(profile_name="page-classifier", region_name="ap-south-1") == "O"
    assert got == [(None, "page-classifier"), (None, "form-novelty"), ("ap-south-1", "page-classifier")]


def test_call_site_uses_federation_in_oidc(monkeypatch):
    monkeypatch.setenv(F.AUTH_ENV, "oidc")
    import importlib   # call sites import the module as classifier.aws_federation or flat; patch both copies so nothing reaches Google/AWS
    fake = lambda *a, **k: types.SimpleNamespace(client=lambda svc, **kw: ("fed", svc))
    for name in ("aws_federation", "classifier.aws_federation"): monkeypatch.setattr(importlib.import_module(name), "get_bedrock_session", fake)
    import blank
    assert blank.make_client() == ("fed", "bedrock-runtime")


def test_smoke_flow(monkeypatch, capsys):
    class RT:
        def converse(self, **k): return {"output": {"message": {"content": [{"text": "ok"}]}}, "usage": {"inputTokens": 5}}
    S = types.SimpleNamespace(client=lambda svc, **k: RT() if svc == "bedrock-runtime" else types.SimpleNamespace(get_caller_identity=lambda: {"Arn": "arn:x/page-classifier"}))
    monkeypatch.setattr(F, "get_bedrock_session", lambda *a, **k: S)
    assert F.smoke() == 0 and "ok" in capsys.readouterr().out
