"""Start the Cloud Run job mrd-intake for a batch (Cloud Run Admin v2 REST). Not exercised locally."""
import os, logging
log = logging.getLogger("mrd.job")


def trigger_intake(batch_id, sha=None):
    project = os.environ.get("GCP_PROJECT", "clinical-infra")
    region = os.environ.get("REGION", "asia-south1")
    job = os.environ.get("INTAKE_JOB", "mrd-intake")
    if os.environ.get("DISABLE_JOB_TRIGGER") == "1":
        return False
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    url = f"https://run.googleapis.com/v2/projects/{project}/locations/{region}/jobs/{job}:run"
    r = AuthorizedSession(creds).post(url, json={"overrides": {"containerOverrides": [{"args": [batch_id] + (["--sha256", sha, "--once"] if sha else [])}]}}, timeout=30)
    if r.status_code >= 300:
        log.error("job trigger failed batch=%s status=%s", batch_id, r.status_code)
        return False
    log.info("job triggered batch=%s", batch_id)
    return True
