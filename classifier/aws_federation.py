"""AWS credentials for Bedrock without AWS keys: GCP service-account -> Google OIDC ID token -> AWS STS AssumeRoleWithWebIdentity.

Same pattern as Even's monorepo (integrations/aws/conn.go, .claude/knowledge/aws-oidc-federation.md):
  1. the Cloud Run job's service account (mrd-pipeline@clinical-infra) impersonates aws-access@even-prod (needs roles/iam.serviceAccountTokenCreator on it);
  2. mint a Google-signed ID token for that SA, audience 588427270277, includeEmail true;
  3. STS AssumeRoleWithWebIdentity -> arn:aws:iam::782595373278:role/GCPBedrockRole (Bedrock) or .../GCPAccessRole (S3 batch), region ap-south-1;
  4. boto3 session with botocore RefreshableCredentials (re-mints the token and re-assumes the role shortly before expiry).

MRD_BEDROCK_AUTH=oidc     -> the above (set in the Cloud Run job).
MRD_BEDROCK_AUTH=profile  -> today's behaviour: boto3.Session(profile_name=...)  (default when unset: lanes, laptops, tests).

Every Bedrock call site goes through session(); get_bedrock_session() is the OIDC-only entry point.
  python -m classifier.aws_federation --smoke     one tiny Converse call (needs the TokenCreator grant)
"""
import os, sys, threading

AUTH_ENV = "MRD_BEDROCK_AUTH"
DEFAULTS = {  # plain env in the job; these are the production values
    "MRD_AWS_TARGET_SA": "aws-access@even-prod.iam.gserviceaccount.com",
    "MRD_AWS_AUDIENCE": "588427270277",
    "MRD_AWS_BEDROCK_ROLE_ARN": "arn:aws:iam::782595373278:role/GCPBedrockRole",
    "MRD_AWS_S3_ROLE_ARN": "arn:aws:iam::782595373278:role/GCPAccessRole",
    "MRD_AWS_REGION": "ap-south-1",
}
SESSION_NAMES = ("page-classifier", "form-novelty")   # RoleSessionName; the stages check the STS ARN ends in /<name>
SMOKE_MODEL = "global.anthropic.claude-sonnet-5-5"

_lock = threading.Lock()
_cache = {}


def mode(env=None):
    return (env if env is not None else os.environ).get(AUTH_ENV, "profile").strip().lower() or "profile"


def _cfg(key, env=None):
    return (env if env is not None else os.environ).get(key) or DEFAULTS[key]


def mint_id_token(target_sa=None, audience=None, env=None):
    """Google-signed OIDC ID token for target_sa (impersonated from the ambient service account), includeEmail true."""
    import google.auth
    from google.auth import impersonated_credentials
    from google.auth.transport.requests import Request
    target_sa = target_sa or _cfg("MRD_AWS_TARGET_SA", env); audience = audience or _cfg("MRD_AWS_AUDIENCE", env)
    source, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    target = impersonated_credentials.Credentials(source_credentials=source, target_principal=target_sa,
                                                  target_scopes=["https://www.googleapis.com/auth/cloud-platform"])
    idc = impersonated_credentials.IDTokenCredentials(target, target_audience=audience, include_email=True)
    idc.refresh(Request())
    return idc.token


def assume_role(role_arn, token, session_name, region, sts_client=None):
    """STS AssumeRoleWithWebIdentity (unsigned call) -> botocore refresh metadata dict."""
    if sts_client is None:
        import boto3
        from botocore import UNSIGNED
        from botocore.config import Config
        sts_client = boto3.client("sts", region_name=region, config=Config(signature_version=UNSIGNED))
    r = sts_client.assume_role_with_web_identity(RoleArn=role_arn, RoleSessionName=session_name, WebIdentityToken=token, DurationSeconds=3600)["Credentials"]
    exp = r["Expiration"]
    return {"access_key": r["AccessKeyId"], "secret_key": r["SecretAccessKey"], "token": r["SessionToken"],
            "expiry_time": exp.isoformat() if hasattr(exp, "isoformat") else str(exp)}


def _refreshable(role_arn, session_name, region, env=None, mint=None, sts_client=None):
    from botocore.credentials import RefreshableCredentials
    mint = mint or mint_id_token
    def fetch():
        return assume_role(role_arn, mint(env=env), session_name, region, sts_client)
    return RefreshableCredentials.create_from_metadata(metadata=fetch(), refresh_using=fetch, method="gcp-oidc-web-identity")


def _session_name(profile_name):
    return profile_name if profile_name in SESSION_NAMES else "page-classifier"   # profile `bedrock` and the rest are the page-classifier identity


def get_bedrock_session(region=None, session_name="page-classifier", role_arn=None, env=None, mint=None, sts_client=None):
    """boto3.Session whose credentials are the OIDC-federated GCPBedrockRole (auto-refreshing). Cached per (role, session name, region)."""
    import boto3, botocore.session
    region = region or _cfg("MRD_AWS_REGION", env); role_arn = role_arn or _cfg("MRD_AWS_BEDROCK_ROLE_ARN", env)
    key = (role_arn, session_name, region)
    with _lock:
        if key not in _cache or mint or sts_client:
            creds = _refreshable(role_arn, session_name, region, env, mint, sts_client)
            bs = botocore.session.get_session(); bs._credentials = creds
            _cache[key] = boto3.Session(botocore_session=bs, region_name=region)
        return _cache[key]


def get_s3_session(region=None, session_name="page-classifier", env=None, **kw):
    """Same, for the S3 batch role (GCPAccessRole)."""
    return get_bedrock_session(region, session_name, role_arn=_cfg("MRD_AWS_S3_ROLE_ARN", env), env=env, **kw)


def session(profile_name=None, region_name=None, **kw):
    """Drop-in for boto3.Session(profile_name=..., region_name=...) at every Bedrock call site."""
    if mode() == "oidc":
        return get_bedrock_session(region_name, _session_name(profile_name))
    import boto3
    if region_name is not None: kw["region_name"] = region_name
    return boto3.Session(profile_name=profile_name, **kw)


def smoke():
    from botocore.config import Config
    s = get_bedrock_session()
    print("sts identity:", s.client("sts").get_caller_identity()["Arn"])
    rt = s.client("bedrock-runtime", config=Config(read_timeout=60, retries={"max_attempts": 1}, user_agent_extra="page-classifier"))
    r = rt.converse(modelId=os.environ.get("MRD_SMOKE_MODEL", SMOKE_MODEL), messages=[{"role": "user", "content": [{"text": "Reply with the word ok."}]}],
                    inferenceConfig={"maxTokens": 8})
    print("converse:", r["output"]["message"]["content"][0]["text"].strip(), r.get("usage"))
    return 0


if __name__ == "__main__":
    if "--smoke" in sys.argv:
        sys.exit(smoke())
    print(__doc__)
