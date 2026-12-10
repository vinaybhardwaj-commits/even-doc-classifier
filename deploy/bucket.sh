#!/usr/bin/env bash
# Idempotent: create gs://clinical-infra-mrd-inbox. Needs storage.buckets.create (Editor has it). Does NOT touch IAM.
set -euo pipefail
PROJECT=clinical-infra; REGION=asia-south1; BUCKET=clinical-infra-mrd-inbox
SERVICE_ORIGIN="${SERVICE_ORIGIN:?set SERVICE_ORIGIN to the https origin of the mrd-upload service}"
if ! gcloud storage buckets describe "gs://$BUCKET" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://$BUCKET" --project "$PROJECT" --location "$REGION" \
    --uniform-bucket-level-access --public-access-prevention
fi
gcloud storage buckets update "gs://$BUCKET" --project "$PROJECT" --versioning --public-access-prevention
CORS=$(mktemp); trap 'rm -f "$CORS"' EXIT
cat > "$CORS" <<JSON
[{"origin":["$SERVICE_ORIGIN"],"method":["PUT","OPTIONS"],"responseHeader":["Content-Type","Content-Range","X-Goog-Resumable"],"maxAgeSeconds":3600}]
JSON
gcloud storage buckets update "gs://$BUCKET" --project "$PROJECT" --cors-file "$CORS"
echo "bucket ready: gs://$BUCKET (upload config/allowlist.json separately; see docs/UPLOAD-TOOL-RUNBOOK.md)"
