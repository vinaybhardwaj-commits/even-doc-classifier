#!/usr/bin/env bash
# Build the mrd-pipeline image with Cloud Build and create / update the Cloud Run job `mrd-pipeline`.  NOT run by the build agent: review, then run by hand.
# Needs: Artifact Registry repo "mrd" (exists: mrd-upload / mrd-intake use it), service account mrd-pipeline@clinical-infra, and the one even-prod grant below. No AWS key secrets any more.
# GRANT (even-prod IAM change, done by Arnav, before the first run): roles/iam.serviceAccountTokenCreator on aws-access@even-prod.iam.gserviceaccount.com for mrd-pipeline@clinical-infra.iam.gserviceaccount.com.
#   gcloud iam service-accounts add-iam-policy-binding aws-access@even-prod.iam.gserviceaccount.com --project even-prod --member serviceAccount:mrd-pipeline@clinical-infra.iam.gserviceaccount.com --role roles/iam.serviceAccountTokenCreator
# Check after the grant (inside the image / job): python -m classifier.aws_federation --smoke
# PRINT_ONLY=1 prints the planned commands instead of running them.
set -euo pipefail
PROJECT=clinical-infra; REGION=asia-south1; REPO=mrd; JOB=mrd-pipeline
SA="mrd-pipeline@$PROJECT.iam.gserviceaccount.com"
cd "$(dirname "$0")/.."
TAG="${TAG:-$(git rev-parse --short HEAD)}"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$REPO/mrd-pipeline:$TAG"
run() { if [ "${PRINT_ONLY:-}" = 1 ]; then echo "+ $*"; else "$@"; fi; }
if [ "${PRINT_ONLY:-}" = 1 ]; then echo "image $IMAGE"; fi
CFG=$(mktemp)
printf 'steps:\n- name: gcr.io/cloud-builders/docker\n  args: ["build","-f","Dockerfile","--build-arg","GIT_SHA=%s","-t","%s","."]\nimages: ["%s"]\n' "$TAG" "$IMAGE" "$IMAGE" > "$CFG"
run gcloud builds submit . --config "$CFG" --project "$PROJECT" --region "$REGION"
# The job definition (service account, 4 vCPU / 16 GiB, task timeout 6 h, max retries 2, env incl. MRD_BEDROCK_AUTH=oidc and the five MRD_AWS_* values) is deploy/mrd-pipeline.job.yaml.
YAML=$(mktemp); sed -e "s#IMAGE_PLACEHOLDER#$IMAGE#" -e "s#GIT_SHA_PLACEHOLDER#$TAG#" deploy/mrd-pipeline.job.yaml > "$YAML"
run gcloud run jobs replace "$YAML" --project "$PROJECT" --region "$REGION"
echo "job $JOB deployed with $IMAGE. Run one batch by hand:  gcloud run jobs execute $JOB --region $REGION --project $PROJECT --args=--batch=<batch_id>"
echo "Trigger (Eventarc -> Workflows -> this job): deploy/deploy_trigger.sh"
