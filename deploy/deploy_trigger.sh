#!/usr/bin/env bash
# Start `mrd-pipeline` when mrd-intake finishes a batch. NOT run by the build agent.
# Intake writes filed/summaries/<batch_id>.json (inbox bucket) as its LAST step, so that object is the "batch ready" marker: no change to intake is needed.
# Eventarc cannot target a Cloud Run job directly, so: GCS object finalized -> Eventarc -> Workflows (deploy/pipeline_trigger_workflow.yaml) -> Cloud Run Admin API jobs.run.
# A re-run of intake rewrites the summary and starts the pipeline again; the runner's lock and stage markers make that safe (done stages are skipped).
# PRINT_ONLY=1 prints the commands.  IAM roles: docs/PIPELINE-PROD.md.
set -euo pipefail
PROJECT=clinical-infra; REGION=asia-south1; INBOX=clinical-infra-mrd-inbox; WF=mrd-pipeline-trigger
TRIGGER_SA="mrd-pipeline-trigger@$PROJECT.iam.gserviceaccount.com"
cd "$(dirname "$0")"
run() { if [ "${PRINT_ONLY:-}" = 1 ]; then echo "+ $*"; else "$@"; fi; }
run gcloud workflows deploy "$WF" --source pipeline_trigger_workflow.yaml --location "$REGION" --project "$PROJECT" --service-account "$TRIGGER_SA"
# path pattern: only the summaries, never inbox/ or work/ objects
run gcloud eventarc triggers create mrd-pipeline-batch-ready --location "$REGION" --project "$PROJECT" \
  --destination-workflow "$WF" --destination-workflow-location "$REGION" \
  --event-filters "type=google.cloud.storage.object.v1.finalized" --event-filters "bucket=$INBOX" \
  --service-account "$TRIGGER_SA"
# Direct GCS events do not support a path pattern on "name" (Eventarc rejects it); the workflow itself ignores every object
# that is not filed/summaries/<batch_id>.json (check_name in pipeline_trigger_workflow.yaml). Deployed this way on 18 Dec 2026.
