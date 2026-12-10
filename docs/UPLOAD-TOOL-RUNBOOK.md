# MRD upload tool: runbook

Spec: `docs/UPLOAD-TOOL-SPEC.md`. Code: `upload/` (Cloud Run service `mrd-upload`), `intake/` (Cloud Run job `mrd-intake`), `common/` (storage layer shared by both; added beyond the spec's directory list), `deploy/`.
All state is GCS JSON/JSONL in `gs://clinical-infra-mrd-inbox`. No patient data is in git; `pages.jsonl` and `filed/records/` hold identifiers and stay in GCS.

## Test locally (no GCP)
    uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements-dev.txt -r upload/requirements.txt -r intake/requirements.txt
    .venv/bin/python -m pytest -q
    .venv/bin/python -m tests.sim_local        # real server + in-memory GCS fake, 3-file batch with one duplicate, stubbed intake

## Deploy (V or Arnav; needs gcloud logged in with Editor on clinical-infra)
1. Create the OAuth web client (Google Cloud console, APIs & Services, Credentials) with the service origin as an authorised JavaScript origin. Note the client id.
2. First deploy to get the service URL: `GOOGLE_CLIENT_ID=<id> deploy/deploy.sh`.
3. `SERVICE_ORIGINS=<https://...run.app> deploy/bucket.sh` (idempotent: bucket, versioning, public access prevention, CORS for PUT).
4. Upload the allowlist (below). Open the service through `gcloud run services proxy mrd-upload --region asia-south1`.
Temporary until Owner acts: the service needs an IAM invoker (not public) and runs as the default compute service account. Go-live items for Owner: public invoker plus app auth, or IAP; runtime SA `mrd-upload@`/`mrd-filer@`; Firestore and copying `filed/records` into `record_scans`; even-prod grants G1/G2.

## Add an operator
Edit and re-upload `config/allowlist.json` (service reloads it within 60 s):
    gcloud storage cp gs://clinical-infra-mrd-inbox/config/allowlist.json .
    # add {"email":"name@example.com","role":"scanner","site":"EHRC"}  (roles: scanner, reviewer, admin)
    gcloud storage cp allowlist.json gs://clinical-infra-mrd-inbox/config/allowlist.json
Versioning is on, so earlier lists are kept. Remove someone by deleting their entry (the old object version stays).

## Rerun a batch
    gcloud run jobs execute mrd-intake --region asia-south1 --args=<BATCH_ID> --wait
One file only: `--args=<BATCH_ID>,--sha256,<SHA256>`. Reruns overwrite `filed/records/<batch>/` and `work/intake/<batch>/` (bucket versioning keeps old versions). Exit code 2 means some files need attention.

## Second read (Bedrock host only)
The job is Gemini-only (`decided_by: gemini_only`) and lists undecided pages in `work/intake/<batch>/needs_second_read.jsonl`. On a Bedrock host with AWS profile `bedrock` and ADC for GCS:
    python -m intake.bedrock_pass <BATCH_ID> [--opus-model <id>]   # default global.anthropic.claude-opus-5-5, role session name page-classifier, no temperature parameter
This writes `second_read.jsonl` and rebuilds the batch's filing records (`readers_agree`, or `opus_adjudicator` when an Opus model is given and the readers disagree).

## Upload verification
Browsers PUT to a staging key `inbox/incoming/<batch>/<sha>-<attempt>.<ext>`; on `done` the server hashes the bytes, checks the file signature, then copies to `inbox/objects/<sha>.<ext>` (create-only). Staging objects are never deleted. Set `SERVICE_ORIGINS` (comma-separated, no trailing slash) on the service and use the same list for `bucket.sh`; the service refuses uploads while it is unset, and only ever hands GCS an origin from this list. Production lists the service URL only. Local origins exist only in dev: the service adds `http://localhost:8080` itself when `DEV_TRUST_IAP_EMAIL=1`, and a dev bucket needs its own CORS entry; never put localhost in the production values. Same-hash races between batches are decided by `inbox/claims/<sha>.json` (generation-matched; an unpromoted claim older than `CLAIM_STALE_MINUTES`, default 10, can be taken over; until then the other batch gets a "retry in a minute" and nothing is marked duplicate); the loser batch shows the file as already received (if the winner never promoted the object, the loser promotes it). Staging attempts are listed in each manifest's `attempts[]` for a later archive sweep. The page sends the Google token in `X-Id-Token` (Authorization is left to Cloud Run IAM).

## Layout in the bucket
`config/allowlist.json`; `inbox/index/...` (listing markers); `inbox/incoming/...` (staging); `inbox/objects/<sha256>.<ext>`; `inbox/batches/<batch>/manifest.json`; `work/queue/<batch>/<sha>.json`; `work/intake/<batch>/...`; `filed/records/<batch>/<doc_id>.json`; `filed/summaries/<batch>.json`.

## Vendored classifier
`intake/vendor/COMMIT` records the even-doc-classifier commit the title rule, catalogue and prompt were copied from. Refresh by copying `taxonomy/form_catalogue.csv`, `taxonomy/even_document_lexicon_l1.csv` and re-checking `classifier_v3.py` against `v3_tier.py`, `v3_readers.py`, `v3_final.py`.
