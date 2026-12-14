#!/usr/bin/env bash
# Build with Cloud Build, push to Artifact Registry repo "mrd", deploy service mrd-upload and job mrd-intake.
# Temporary (no Owner): public invoker (--allow-unauthenticated); the app does its own sign-in. The service runs as mrd-upload@ (must exist, with Secret Accessor on mrd-jwt-secret and bucket access).
set -euo pipefail
PROJECT=clinical-infra; REGION=asia-south1; REPO=mrd
GOOGLE_OAUTH_CLIENT_ID="${GOOGLE_OAUTH_CLIENT_ID:?set GOOGLE_OAUTH_CLIENT_ID (OAuth web client id)}"
TAG="${TAG:-$(git rev-parse --short HEAD)}"
REG="$REGION-docker.pkg.dev/$PROJECT/$REPO"
cd "$(dirname "$0")/.."
# "^@^" makes gcloud split on "@" so SERVICE_ORIGINS may itself contain commas.
SERVICE_ENV="^@^GOOGLE_OAUTH_CLIENT_ID=$GOOGLE_OAUTH_CLIENT_ID@SERVICE_ORIGINS=${SERVICE_ORIGINS:-}@INBOX_BUCKET=clinical-infra-mrd-inbox@GCP_PROJECT=$PROJECT@REGION=$REGION@INTAKE_JOB=mrd-intake"
# Secrets come from Secret Manager (never from this script or the shell): V creates them first, see docs/UPLOAD-TOOL-RUNBOOK.md.
SERVICE_SECRETS="MRD_JWT_SECRET=mrd-jwt-secret:latest"       # sign-in uses Google ID tokens: no OAuth client secret exists
if [ "${PRINT_SECRETS_ONLY:-}" = 1 ]; then echo "$SERVICE_SECRETS"; exit 0; fi   # used by tests/mrd/test_deploy.py
if [ "${PRINT_ENV_ONLY:-}" = 1 ]; then echo "$SERVICE_ENV"; exit 0; fi   # used by tests/mrd/test_deploy.py
gcloud artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION" --project "$PROJECT"
build() {  # $1 = dockerfile dir, $2 = image name
  local cfg; cfg=$(mktemp)
  printf 'steps:\n- name: gcr.io/cloud-builders/docker\n  args: ["build","-f","%s/Dockerfile","-t","%s","."]\nimages: ["%s"]\n' "$1" "$REG/$2:$TAG" "$REG/$2:$TAG" > "$cfg"
  gcloud builds submit . --config "$cfg" --project "$PROJECT" --region "$REGION"; rm -f "$cfg"
}
build upload mrd-upload
build intake mrd-intake
gcloud run deploy mrd-upload --image "$REG/mrd-upload:$TAG" --project "$PROJECT" --region "$REGION" \
  --min-instances 0 --max-instances 3 --memory 1Gi --allow-unauthenticated \
  --service-account mrd-upload@clinical-infra.iam.gserviceaccount.com \
  --set-env-vars "$SERVICE_ENV" --set-secrets "$SERVICE_SECRETS"
gcloud run jobs deploy mrd-intake --image "$REG/mrd-intake:$TAG" --project "$PROJECT" --region "$REGION" \
  --memory 4Gi --cpu 2 --task-timeout 3600s --max-retries 0 --set-env-vars "INBOX_BUCKET=clinical-infra-mrd-inbox"
URL=$(gcloud run services describe mrd-upload --project "$PROJECT" --region "$REGION" --format 'value(status.url)')
echo "deployed $TAG. Service URL: $URL"
[ -n "${SERVICE_ORIGINS:-}" ] || echo "NEXT: redeploy with SERVICE_ORIGINS=$URL (the service refuses uploads until it is set), then run bucket.sh with the same value."
