import os, subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def emitted_env(origins):
    env = {**os.environ, "PRINT_ENV_ONLY": "1", "GOOGLE_OAUTH_CLIENT_ID": "cid.apps.example", "SERVICE_ORIGINS": origins}
    return subprocess.run(["bash", os.path.join(ROOT, "deploy/deploy.sh")], env=env, capture_output=True, text=True, check=True).stdout.strip()


def parse_gcloud_env(arg):
    """gcloud --set-env-vars syntax: optional ^DELIM^ prefix picks the pair separator (default comma)."""
    delim = ","
    if arg.startswith("^"):
        delim, arg = arg[1:].split("^", 1)[0], arg.split("^", 2)[2]
    return dict(kv.split("=", 1) for kv in arg.split(delim))


def test_d2_multi_origin_survives_gcloud_parsing():
    arg = emitted_env("https://a.example,https://b.example")
    assert arg.startswith("^@^")
    env = parse_gcloud_env(arg)
    assert env["SERVICE_ORIGINS"] == "https://a.example,https://b.example"
    assert env["GOOGLE_OAUTH_CLIENT_ID"] == "cid.apps.example" and env["INBOX_BUCKET"] == "clinical-infra-mrd-inbox" and env["INTAKE_JOB"] == "mrd-intake"
    assert set(env) == {"GOOGLE_OAUTH_CLIENT_ID", "SERVICE_ORIGINS", "INBOX_BUCKET", "GCP_PROJECT", "REGION", "INTAKE_JOB"}


def test_d3_no_localhost_in_production_defaults():
    assert "localhost" not in emitted_env("https://a.example")
    for f in ("deploy/deploy.sh", "deploy/bucket.sh"):
        assert "localhost:8080" not in open(os.path.join(ROOT, f)).read().replace("production only, no localhost", "")
    rb = open(os.path.join(ROOT, "docs/UPLOAD-TOOL-RUNBOOK.md")).read()
    assert not any("SERVICE_ORIGINS=" in l and "localhost" in l for l in rb.splitlines())


def test_d4_secrets_come_from_secret_manager_not_env():
    env = {**os.environ, "PRINT_SECRETS_ONLY": "1", "GOOGLE_OAUTH_CLIENT_ID": "cid.apps.example"}
    out = subprocess.run(["bash", os.path.join(ROOT, "deploy/deploy.sh")], env=env, capture_output=True, text=True, check=True).stdout.strip()
    assert dict(kv.split("=", 1) for kv in out.split(",")) == {"MRD_JWT_SECRET": "mrd-jwt-secret:latest"}
    assert '--set-secrets "$SERVICE_SECRETS"' in open(os.path.join(ROOT, "deploy/deploy.sh")).read()
    assert "SECRET" not in emitted_env("https://a.example")          # no secret name or value in the plain env string


def test_d5_service_runs_as_mrd_upload_sa_and_no_client_secret():
    sh = open(os.path.join(ROOT, "deploy/deploy.sh")).read()
    assert "--service-account mrd-upload@clinical-infra.iam.gserviceaccount.com" in sh
    assert "GOOGLE_OAUTH_CLIENT_SECRET" not in sh and "oauth-client-secret" not in sh
