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
