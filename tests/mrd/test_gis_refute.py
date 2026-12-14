"""Refuter attack tests for the GIS ID-token sign-in (branch mrd-gis-build). Passing tests = defence holds; strict xfail = open finding
(see .bc/REPORT.md). No builder code is edited here."""
import asyncio, json, logging, os, re, subprocess, threading, time
import pytest
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from mrdcommon.store import MemoryStore
from upload.app import create_app, CSP
from upload.fake_google import FakeGoogle
from upload import auth as A
from tests.mrd.conftest import allow

STAFF, VENDOR = "staff@even.in", "vendor@gmail.test"
ORIGIN = "https://svc.example.test"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
USERS = [{"email": STAFF, "role": "scanner", "site": "EHRC"},
         {"email": VENDOR, "role": "scanner", "site": "EHRC", "external": True},
         {"email": "admin@even.in", "role": "admin", "site": "EHRC"}]


class Env:
    def __init__(self, fetch=None, store=None):
        self.store, self.fg, self.now, self.fetches = store or MemoryStore(), FakeGoogle(), [time.time()], []
        allow(self.store, USERS)
        def counted():
            self.fetches.append(threading.current_thread().name)
            try:
                asyncio.get_running_loop(); self.on_loop = True
            except RuntimeError:
                self.on_loop = False
            return (fetch or self.fg.jwks)()
        self.on_loop = None
        self.oauth = A.GoogleOAuth(self.fg.client_id, "test-jwt-secret-0123456789-abcdefghijklmnop", fetch_jwks=counted, clock=lambda: self.now[0])
        self.app = create_app(store=self.store, oauth=self.oauth, trigger=lambda b: True, dev_trust=False, service_origins=[ORIGIN])
        self.app.state.auth.allowlist.clock = lambda: self.now[0]
        self.c = TestClient(self.app, base_url=ORIGIN, headers={"X-Requested-With": "mrd"}, follow_redirects=False, raise_server_exceptions=False)

    def nonce(self):
        return self.c.get("/auth/config").json()["nonce"]

    def post(self, cred, headers=None):
        return self.c.post("/auth/google/idtoken", json={"credential": cred}, headers={"Origin": ORIGIN, **(headers or {})})

    def raw(self, claims_edit=None, head_edit=None, sign=True, nonce=None):
        """A Google-style token with arbitrary header/claims, re-signed with the real key unless sign=False."""
        n = self.nonce() if nonce is None else nonce
        h, b, s = self.fg.token(VENDOR, nonce=n).split(".")
        head, body = json.loads(A._b64d(h)), json.loads(A._b64d(b))
        if head_edit: head = head_edit(head)
        if claims_edit: body = claims_edit(body)
        h, b = A._b64e(json.dumps(head).encode()), A._b64e(json.dumps(body).encode())
        if sign:
            s = A._b64e(self.fg.key.sign(f"{h}.{b}".encode(), padding.PKCS1v15(), hashes.SHA256()))
        return f"{h}.{b}.{s}"


def ok(r):
    return r.status_code == 200 and any(h.startswith(A.SESSION_COOKIE + "=") and "Max-Age=0" not in h for h in r.headers.get_list("set-cookie"))


def no_session(r):
    assert r.status_code != 200 and not ok(r), (r.status_code, r.text)


@pytest.fixture
def e():
    return Env()


# ---- forged tokens ---------------------------------------------------------------------------------------------------------------------
def test_alg_none_unsigned(e):
    no_session(e.post(e.raw(head_edit=lambda h: {**h, "alg": "none"}, sign=False).rsplit(".", 1)[0] + "."))
    no_session(e.post(e.raw(head_edit=lambda h: {**h, "alg": "None"}, sign=False)))


def test_hs256_signed_with_public_key(e):
    import hmac, hashlib
    jwk = e.fg.jwks()["k1"]
    for secret in (jwk["n"].encode(), json.dumps(jwk).encode(), A._b64d(jwk["n"])):
        h = A._b64e(json.dumps({"alg": "HS256", "kid": "k1"}).encode())
        b = A._b64e(json.dumps({"iss": "https://accounts.google.com", "aud": e.fg.client_id, "sub": "1", "email": VENDOR, "email_verified": True,
                                "iat": int(time.time()), "exp": int(time.time()) + 600, "nonce": e.nonce()}).encode())
        no_session(e.post(f"{h}.{b}.{A._b64e(hmac.new(secret, f'{h}.{b}'.encode(), hashlib.sha256).digest())}"))


def test_other_key_same_kid_and_junk_signatures(e):
    no_session(e.post(e.fg.token(VENDOR, nonce=e.nonce(), key=FakeGoogle().key)))
    t = e.raw(); h, b, s = t.split(".")
    for bad in (f"{h}.{b}.{s}A", f"{h}.{b}.{s}=", f"{h}.{b}.", f"{h}.{b}", f"{h}.{b}.{s}.x", t + " ", ""):
        no_session(e.post(bad))


def test_kid_type_confusion_no_500(e):
    for kid in (["k1"], {"a": 1}, None, 1):
        r = e.post(e.raw(head_edit=lambda h: {**h, "kid": kid}))
        assert r.status_code == 403, (kid, r.status_code)


# ---- aud / azp / iss / time ------------------------------------------------------------------------------------------------------------
def test_aud_variants(e):
    for aud in ("other.apps.example", [], ["other"], e.fg.client_id + " ", e.fg.client_id.upper(), None, {"x": e.fg.client_id}):
        no_session(e.post(e.raw(lambda c: {**c, "aud": aud})))


def test_multi_aud_token_for_another_client_is_refused(e):
    no_session(e.post(e.raw(lambda c: {**c, "aud": ["other.apps.example", e.fg.client_id], "azp": "other.apps.example"})))


def test_iss_variants(e):
    for iss in ("http://accounts.google.com", "https://accounts.google.com/", "accounts.google.com.evil.test", "https://evil.test",
                "", None, ["https://accounts.google.com"]):
        no_session(e.post(e.raw(lambda c: {**c, "iss": iss})))


def test_time_claims(e):
    t = int(e.now[0])
    no_session(e.post(e.raw(lambda c: {**c, "exp": t - 61})))
    no_session(e.post(e.raw(lambda c: {**c, "iat": t + 120})))
    for v in ("9999999999", None, True, [t + 600]):
        no_session(e.post(e.raw(lambda c: {**c, "exp": v})))
    no_session(e.post(e.raw(lambda c: {k: x for k, x in c.items() if k != "iat"})))
    assert ok(e.post(e.raw(lambda c: {**c, "exp": t - 30})))                                      # inside the 60 s skew


def test_missing_sub(e):
    no_session(e.post(e.raw(lambda c: {k: x for k, x in c.items() if k != "sub"})))


# ---- JWKS ------------------------------------------------------------------------------------------------------------------------------
def test_jwks_fetch_failure_fails_closed():
    def boom():
        raise OSError("network down")
    e = Env(fetch=boom)
    r = e.post(e.fg.token(VENDOR, nonce=e.nonce()))
    assert r.status_code == 403 and not ok(r)


def test_jwks_garbage_fails_closed():
    e = Env(fetch=lambda: {"k1": {"kty": "oct", "k": "AAAA"}})
    no_session(e.post(e.fg.token(VENDOR, nonce=e.nonce())))


def test_kid_rotation_refreshes_once(e):
    assert ok(e.post(e.fg.token(VENDOR, nonce=e.nonce())))
    new = FakeGoogle(kid="k2"); e.fg.key, e.fg.kid = new.key, "k2"
    assert not ok(e.post(e.fg.token(VENDOR, nonce=e.nonce())))               # inside the 60 s throttle: refused, no extra fetch
    assert len(e.fetches) == 1
    e.now[0] += 61
    assert ok(e.post(e.fg.token(VENDOR, nonce=e.nonce())))
    assert len(e.fetches) == 2


def test_unknown_kid_spam_does_not_force_a_fetch_each_time(e):
    e.post(e.fg.token(VENDOR, nonce=e.nonce()))
    for i in range(20):
        e.post(e.raw(head_edit=lambda h: {**h, "kid": f"bogus{i}"}))
    assert len(e.fetches) <= 3, len(e.fetches)


def test_jwks_fetch_not_on_event_loop(e):
    e.post(e.fg.token(VENDOR, nonce=e.nonce()))
    assert e.fetches and e.on_loop is False


# ---- nonce -----------------------------------------------------------------------------------------------------------------------------
def test_nonce_missing_mismatched_cookie_absent_forged(e):
    no_session(e.post(e.raw(lambda c: {k: x for k, x in c.items() if k != "nonce"})))
    no_session(e.post(e.raw(lambda c: {**c, "nonce": "0" * 64})))
    no_session(e.post(e.raw(lambda c: {**c, "nonce": None})))
    n = e.nonce(); e.c.cookies.clear()
    no_session(e.post(e.fg.token(VENDOR, nonce=n)))                                                 # cookie absent
    other = A.GoogleOAuth(e.fg.client_id, "attacker-secret-0123456789-abcdefghijklmnopq", clock=lambda: e.now[0])
    n, ck = other.new_nonce(); e.c.cookies.clear(); e.c.cookies.set(A.NONCE_COOKIE, ck, path="/auth/google")
    no_session(e.post(e.fg.token(VENDOR, nonce=n)))                                                 # cookie signed with wrong key


def test_nonce_from_one_page_not_usable_with_another_pages_cookie(e):
    n1 = e.nonce(); n2 = e.nonce()                                                                   # cookie now holds n2
    no_session(e.post(e.fg.token(VENDOR, nonce=n1)))


def test_replayed_token_and_nonce_cookie_refused(e):
    n = e.nonce(); ck = e.c.cookies.get(A.NONCE_COOKIE); tok = e.fg.token(VENDOR, nonce=n)
    assert ok(e.post(tok))
    e.c.cookies.clear(); e.c.cookies.set(A.NONCE_COOKIE, ck, path="/auth/google")                     # attacker re-presents both
    no_session(e.post(tok))


# ---- CSRF / origin ---------------------------------------------------------------------------------------------------------------------
def test_csrf_header_required_on_every_state_changing_route(e):
    bare = TestClient(e.app, base_url=ORIGIN, raise_server_exceptions=False)
    for p in ("/auth/google/idtoken", "/auth/logout", "/api/batches", "/api/batches/B1/files", "/api/batches/B1/files/x/done", "/api/batches/B1/close"):
        for h in ({}, {"X-Requested-With": "XMLHttpRequest"}, {"X-Requested-With": "MRD"}):
            assert bare.post(p, json={}, headers={"Origin": ORIGIN, **h}).status_code == 403, (p, h)
        for m in ("put", "delete", "patch"):
            assert getattr(bare, m)(p).status_code in (403, 405)


def test_origin_variants_refused(e):
    for o in (None, "null", "https://evil.test", ORIGIN + ".evil.test", "http://svc.example.test", ORIGIN.upper(), ORIGIN + ":443x"):
        n = e.nonce()
        r = e.c.post("/auth/google/idtoken", json={"credential": e.fg.token(VENDOR, nonce=n)}, headers={"Origin": o} if o else {})
        no_session(r)


def test_no_cors_grant(e):
    r = e.c.options("/auth/google/idtoken", headers={"Origin": "https://evil.test", "Access-Control-Request-Method": "POST",
                                                     "Access-Control-Request-Headers": "x-requested-with"})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}


# ---- session cookie --------------------------------------------------------------------------------------------------------------------
def test_session_cookie_flags_and_no_fixation(e):
    e.c.cookies.set(A.SESSION_COOKIE, "attacker-planted")
    r = e.post(e.fg.token(VENDOR, nonce=e.nonce()))
    ck = [h for h in r.headers.get_list("set-cookie") if h.startswith(A.SESSION_COOKIE + "=")][0]
    assert all(f in ck for f in ("HttpOnly", "Secure", "SameSite=lax", "Path=/")) and "Domain" not in ck
    assert "attacker-planted" not in ck


def test_session_token_tampering(e):
    assert ok(e.post(e.fg.token(VENDOR, nonce=e.nonce())))
    good = e.c.cookies.get(A.SESSION_COOKIE); h, b, s = good.split(".")
    body = json.loads(A._b64d(b))
    for forged in (f"{A._b64e(json.dumps({'alg':'none'}).encode())}.{b}.",
                   f"{h}.{A._b64e(json.dumps({**body, 'email': 'admin@even.in', 'hd': 'even.in'}).encode())}.{s}",
                   e.fg.token("admin@even.in", hd="even.in")):                                       # a Google ID token is not a session
        e.c.cookies.clear(); e.c.cookies.set(A.SESSION_COOKIE, forged)
        assert e.c.get("/api/me").status_code == 401


def test_logout_clears_cookie_and_sessions_valid_after_revokes(e):
    assert ok(e.post(e.fg.token(VENDOR, nonce=e.nonce())))
    tok = e.c.cookies.get(A.SESSION_COOKIE)
    r = e.c.post("/auth/logout")
    assert any(h.startswith(A.SESSION_COOKIE + "=") and "Max-Age=0" in h for h in r.headers.get_list("set-cookie"))
    users = [dict(u) for u in USERS]; users[1]["sessions_valid_after"] = "2099-01-01T00:00:00Z"; allow(e.store, users); e.now[0] += 61
    e.c.cookies.clear(); e.c.cookies.set(A.SESSION_COOKIE, tok)
    assert e.c.get("/api/me").status_code == 401


def test_logout_invalidates_server_side(e):
    assert ok(e.post(e.fg.token(VENDOR, nonce=e.nonce())))
    tok = e.c.cookies.get(A.SESSION_COOKIE); e.c.post("/auth/logout")
    e.c.cookies.clear(); e.c.cookies.set(A.SESSION_COOKIE, tok)
    assert e.c.get("/api/me").status_code == 401


def test_inactive_mid_session(e):
    assert ok(e.post(e.fg.token(VENDOR, nonce=e.nonce())))
    users = [dict(u) for u in USERS]; users[1]["active"] = "true"; allow(e.store, users); e.now[0] += 61
    r = e.c.get("/api/me")
    assert r.status_code == 401 and "Max-Age=0" in r.headers.get("set-cookie", "")


# ---- identity rules --------------------------------------------------------------------------------------------------------------------
def test_hd_spoofing_and_email_verified(e):
    def sign(email, **kw):
        return e.post(e.raw(lambda c: {**{k: v for k, v in c.items() if k != "hd"}, "email": email, **kw}))
    no_session(sign(STAFF))                                                                        # consumer account with even.in email, no hd
    no_session(sign(STAFF, hd="EVEN.IN"))
    no_session(sign(STAFF, hd=["even.in"]))
    no_session(sign(STAFF, hd="even.in.evil.test"))
    no_session(sign("staff@even.in.evil.test", hd="even.in"))                                    # not listed / not external
    no_session(sign("staff@evеn.in", hd="even.in"))                                              # Cyrillic e
    no_session(sign("STAFF@EVEN.IN", hd="even.in", email_verified="true"))
    no_session(sign(STAFF, hd="even.in", email_verified=1))
    no_session(sign(VENDOR, email_verified=False))
    assert ok(sign("STAFF@EVEN.IN", hd="even.in"))


def test_allowlist_read_failure_fails_closed():
    class Broken(MemoryStore):
        def get_json(self, key, default=None):
            if key == A.ALLOWLIST_KEY:
                raise RuntimeError("gcs down")
            return super().get_json(key, default)
    e = Env(store=Broken())
    r = e.post(e.fg.token(VENDOR, nonce=e.nonce()))
    assert r.status_code >= 400 and not ok(r)
    from tests.mrd.conftest import hdr
    e.c.cookies.clear(); assert e.c.get("/api/me", headers=hdr(VENDOR)).status_code >= 400


def test_allowlist_malformed_fails_closed():
    s = MemoryStore(); e = Env(store=s); s.put_bytes(A.ALLOWLIST_KEY, b"{not json")
    r = e.post(e.fg.token(VENDOR, nonce=e.nonce()))
    assert r.status_code >= 400 and not ok(r)


# ---- CSP, leftovers, logs --------------------------------------------------------------------------------------------------------------
def test_csp_allows_gis_and_nothing_broader(e):
    csp = e.c.get("/").headers["content-security-policy"]
    assert csp == CSP
    d = dict((p.split(" ", 1) + [""])[:2] for p in (x.strip() for x in csp.split(";")) if p)
    hosts = {t for v in d.values() for t in v.split() if t.startswith("http")}
    assert hosts <= {"https://accounts.google.com/gsi/client", "https://accounts.google.com/gsi/style", "https://accounts.google.com/gsi/",
                     "https://storage.googleapis.com"}
    assert "*" not in csp and "data:" not in d["script-src"] and "unsafe-eval" not in csp
    assert d["frame-ancestors"] == "'none'" and d["object-src"] == "'none'"


def test_csp_script_src_has_no_unsafe_inline():
    assert "'unsafe-inline'" not in CSP.split("script-src", 1)[1].split(";")[0]


def test_no_code_flow_routes_or_client_secret(e):
    for p in ("/auth/google/start", "/auth/google/callback", "/auth/google/start?who=staff"):
        assert e.c.get(p).status_code in (404, 405)
    out = subprocess.run(["grep", "-rniE", "client_secret|GOOGLE_OAUTH_CLIENT_SECRET|oauth2/v2/token|oauth2.googleapis.com/token",
                          "upload", "deploy", "mrdcommon"], cwd=ROOT, capture_output=True, text=True).stdout
    assert out == "", out


def test_no_tokens_emails_or_nonces_in_logs(e, caplog):
    caplog.set_level(logging.DEBUG)
    n = e.nonce(); tok = e.fg.token(VENDOR, nonce=n)
    e.post(tok); e.post(e.raw(lambda c: {**c, "aud": "x"})); e.post("not.a.jwt"); e.post(tok[:-5] + "AAAAA")
    e.post(e.raw(lambda c: {**c, "email": "notlisted@gmail.test"}))
    blob = "\n".join(r.getMessage() for r in caplog.records)
    for s in (tok, tok.split(".")[1], tok.split(".")[2][:20], n, VENDOR, "notlisted", "gmail"):
        assert s not in blob
    assert not re.search(r"eyJ[A-Za-z0-9_-]{10,}", blob)


def test_dev_trust_off_in_prod_deploy():
    env = subprocess.run(["bash", "deploy/deploy.sh"], cwd=ROOT, env={**os.environ, "PRINT_ENV_ONLY": "1", "GOOGLE_OAUTH_CLIENT_ID": "x"},
                         capture_output=True, text=True).stdout
    assert "DEV_TRUST" not in env
    e = Env(); bare = TestClient(e.app, base_url=ORIGIN)
    assert bare.get("/api/me", headers={"x-dev-email": STAFF}).status_code == 401


# ---- round 2 (c840367): new code from the fixes ------------------------------------------------------------------------------------------
def test_no_inline_event_handlers_under_strict_csp():
    for f in ("upload/static/app.js", "upload/static/index.html"):
        src = open(os.path.join(ROOT, f)).read()
        assert not re.search(r"\son[a-z]+\s*=\s*[\"']", src), f


def test_static_mount_serves_only_the_page_assets(e):
    assert e.c.get("/static/app.js").status_code == 200
    for p in ("/static/../auth.py", "/static/%2e%2e/auth.py", "/static/", "/static/..%2fapp.py"):
        r = e.c.get(p); assert r.status_code in (404, 400, 405) and "import" not in r.text, p
    assert e.c.get("/static/app.js").headers["content-security-policy"] == CSP


def test_failed_token_does_not_burn_the_nonce(e):
    n = e.nonce()
    no_session(e.post(e.fg.token(VENDOR, nonce=n, key=FakeGoogle().key)))     # attacker without a valid token cannot spend a victim's nonce
    o = e.oauth; nn, ck = o.new_nonce()
    with pytest.raises(ValueError): o.identity(e.fg.token(VENDOR, nonce=nn, key=FakeGoogle().key), ck)
    assert o.identity(e.fg.token(VENDOR, nonce=nn), ck)["email"] == VENDOR


def test_nonce_replay_across_instances(e):
    n = e.nonce(); ck = e.c.cookies.get(A.NONCE_COOKIE); tok = e.fg.token(VENDOR, nonce=n)
    assert ok(e.post(tok))
    other = A.GoogleOAuth(e.fg.client_id, e.oauth.jwt_secret, fetch_jwks=e.fg.jwks, clock=lambda: e.now[0], store=e.store)   # second Cloud Run instance, same bucket
    with pytest.raises(ValueError):
        other.identity(tok, ck)


def test_unknown_kid_spam_throttled_even_when_fetch_fails():
    calls = []
    fg = FakeGoogle()
    def flaky():
        calls.append(1)
        if len(calls) > 1:
            raise OSError("google slow")
        return fg.jwks()
    now = [time.time()]
    o = A.GoogleOAuth(fg.client_id, "test-jwt-secret-0123456789-abcdefghijklmnop", fetch_jwks=flaky, clock=lambda: now[0])
    o._jwks(); now[0] += 61                                                                       # past the throttle window; Google now failing
    for i in range(20):
        nn, ck = o.new_nonce()
        with pytest.raises(Exception):
            o.identity(fg.token(VENDOR, nonce=nn, kid=f"bogus{i}"), ck)
    assert len(calls) <= 3, len(calls)


def test_logout_still_clears_cookie_when_revocation_write_fails(e):
    assert ok(e.post(e.fg.token(VENDOR, nonce=e.nonce())))
    def boom(*a, **k):
        raise RuntimeError("gcs down")
    e.app.state.auth.revocations.store = type("S", (), {"put_json": boom, "exists": lambda *a: False})()
    r = e.c.post("/auth/logout")
    assert any(h.startswith(A.SESSION_COOKIE + "=") and "Max-Age=0" in h for h in r.headers.get_list("set-cookie"))


def test_revocation_seen_by_other_instance_and_forged_jti_cannot_revoke(e):
    assert ok(e.post(e.fg.token(VENDOR, nonce=e.nonce())))
    tok = e.c.cookies.get(A.SESSION_COOKIE)
    e2 = create_app(store=e.store, oauth=e.oauth, trigger=lambda b: True, dev_trust=False, service_origins=[ORIGIN])
    c2 = TestClient(e2, base_url=ORIGIN, headers={"X-Requested-With": "mrd"})
    c2.cookies.set(A.SESSION_COOKIE, tok); assert c2.get("/api/me").status_code == 200
    e.c.post("/auth/logout"); e.now[0] += 31
    assert c2.get("/api/me").status_code == 401                                                     # other instance, after the 30 s miss cache
    before = len(e.store.list(A.REVOKED_PREFIX))
    bare = TestClient(e.app, base_url=ORIGIN, headers={"X-Requested-With": "mrd"})
    bare.cookies.set(A.SESSION_COOKIE, "x.y.z"); bare.post("/auth/logout")
    assert len(e.store.list(A.REVOKED_PREFIX)) == before                                             # unsigned cookie writes nothing


# ---- round 3 (e9bacb4): GCS used-nonce marker + delegated Results click -------------------------------------------------------------------
def test_nonce_marker_write_failure_fails_closed(e):
    n = e.nonce(); tok = e.fg.token(VENDOR, nonce=n)
    real = e.store.put_json
    def put(key, obj, if_generation=None):
        if key.startswith(A.USED_NONCE_PREFIX):
            raise RuntimeError("gcs down")
        return real(key, obj, if_generation)
    e.store.put_json = put
    no_session(e.post(tok))


def test_create_app_wires_shared_store_and_marker_hides_nonce(e):
    assert e.oauth.store is e.store
    n = e.nonce(); ck = e.c.cookies.get(A.NONCE_COOKIE); tok = e.fg.token(VENDOR, nonce=n)
    assert ok(e.post(tok))
    keys = e.store.list(A.USED_NONCE_PREFIX)
    assert len(keys) == 1 and n not in keys[0]                                                       # hashed, never the raw nonce
    e2 = Env(store=e.store); e2.oauth.store = e.store                                                 # fresh instance, same bucket
    e2.c.cookies.set(A.NONCE_COOKIE, ck, path="/auth/google")
    no_session(e2.post(tok))


def test_results_button_delegated_and_escaped():
    js = open(os.path.join(ROOT, "upload/static/app.js")).read()
    assert 'data-bid="${esc(b.batch_id)}"' in js and "addEventListener('click'" in js and "closest('button[data-bid]')" in js
