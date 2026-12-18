# Deploy notes: upload-drive-v2 (mrd-upload only)

Changes: `upload/static/` (new drive picker + engine `drive.js`), `upload/batches.py` (`source_path` provenance, `known_shas`), `upload/app.py` (`POST /api/files/known`). Auth, allowlist and object naming are untouched. No bucket, IAM, env or secret changes; the intake job is unchanged (no need to redeploy `mrd-intake`).

Preferred (same flags as production, builds the image from the current commit):

    GOOGLE_OAUTH_CLIENT_ID=<existing client id> SERVICE_ORIGINS=<existing service URL> deploy/deploy.sh

Image only, with the exact `gcloud run deploy` for the service (after `gcloud builds submit` has pushed `$REG/mrd-upload:$TAG`):

    TAG=$(git rev-parse --short HEAD); REG=asia-south1-docker.pkg.dev/clinical-infra/mrd
    gcloud run deploy mrd-upload --image "$REG/mrd-upload:$TAG" --project clinical-infra --region asia-south1 \
      --min-instances 0 --max-instances 3 --memory 1Gi --allow-unauthenticated \
      --service-account mrd-upload@clinical-infra.iam.gserviceaccount.com \
      --set-env-vars "^@^GOOGLE_OAUTH_CLIENT_ID=<id>@SERVICE_ORIGINS=<url>@INBOX_BUCKET=clinical-infra-mrd-inbox@GCP_PROJECT=clinical-infra@REGION=asia-south1@INTAKE_JOB=mrd-intake" \
      --set-secrets "MRD_JWT_SECRET=mrd-jwt-secret:latest"

Smoke test after deploy: sign in, "Choose drive or folder" on a small test folder, check the summary and "Upload all"; a re-pick must upload 0 new. Use only non-patient test files.


# Deploy notes: mrd-pipeline with MedGemma ON (mrd-live-on, 18 Dec 2026)

Production default is now `routing/mrd-live.yaml`: C10 classifies every page, the MedGemma reader reads every page, Opus only for pages MedGemma is unsure of (<= 5% per stage), no Sonnet. `python -m classifier.run.batch` uses it when neither `--routing` nor `ROUTING_CONFIG` is given; the job yaml also sets `ROUTING_CONFIG=routing/mrd-live.yaml`.

Order (orchestrator, gcloud as V, project clinical-infra):

1. `deploy/modal_secret.sh` on a machine whose `~/.modal.toml` holds the MRD Modal token (active profile; `MODAL_PROFILE=<name>` to pick another). Creates `mrd-modal-token-id` / `mrd-modal-token-secret` and grants `roles/secretmanager.secretAccessor` to `mrd-pipeline@clinical-infra.iam.gserviceaccount.com`. Values are piped, never printed.
2. `deploy/deploy_pipeline.sh` (builds the image with the `modal` client, replaces the job; the job yaml mounts the two secrets as `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET`).
3. Opus needs Arnav's even-prod grant (TokenCreator on aws-access@even-prod). **Until it exists the job still runs**: the start-up check logs `opus fallback unavailable` once and writes `opus_fallback: {available: false, ...}` in `run_summary.json`; pages MedGemma is unsure of stay low-confidence (classify `medgemma_c10_lowconf`, agreement forced below 0.6 so they go to review; read `read_lowconf`) or unresolved. Nothing is filed on an unsure answer. Once the grant exists nothing needs redeploying.

**Rollback to the old pipeline (one env change):** set `ROUTING_CONFIG` to `legacy` (job yaml value, or `gcloud run jobs update mrd-pipeline --update-env-vars ROUTING_CONFIG=legacy --region asia-south1 --project clinical-infra`). `legacy` = the pre-MedGemma behaviour (`ref/<prefix>/routing.yaml` if present, else `classifier/run/routing.default.yaml`). A batch whose stage markers already exist resumes with the routing it started with only if you also `--force classify`.

Swapping a model later: edit `medgemma.classify.adapter` / `medgemma.read.adapter` in `routing/mrd-live.yaml` (Reader B, Classifier 11) and redeploy.
