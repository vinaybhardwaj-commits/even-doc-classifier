# mrd-pipeline: every upload batch, automatically, into filing-staging

`python -m classifier.run.batch --batch <batch_id>` runs the existing stages for one batch of the MRD upload tool:
fetch (inbox manifest, objects, reference data) → ingest → route → classify → read → identity → resolve → doclevel (linker v7.1, newborn + restore rules) → report → file (cohort tags, schema-validated) → review records → `run_summary.json`.
No stage logic changed; `classifier/run/batch.py` only adds the batch adapter, GCS stage markers, retries, `pipeline_error` records and the upload of the package.

## Where things land (bucket `clinical-infra-mrd-drive-mirror`)
| Path | What |
|---|---|
| `filing-staging/<hosp>/batch-<id>/` | filing package, same layout as run-20261212b (`gcs/`, `firestore/A|C|no_membership|preview_only`, `_unlinked`, `_no_even_record`, `manifest.jsonl`, `summary.json`, `index.csv`, `blank_form.jsonl`, cohort files) + `run_summary.json`. Apply with `docs/filing/APPLY-NOTES.md` |
| `review/<HOSP>/<key>.json`, `review/<HOSP>/index/batch-<id>.csv`, `review/pages/<sha>/<n>.jpg` | review records (unlinked, blank forms, `pipeline_error`); human decisions in `review/decisions/` are read back by the resolver |
| `pipeline/markers/<id>/<stage>.json` | stage markers (written after the stage output is synced) |
| `pipeline/work/<id>/` | work-dir snapshot used to resume in a fresh container |
| `pipeline/locks/<id>.json` | one runner per batch (6 h TTL; same Cloud Run execution may re-take it) |

## Idempotent, resumable, failure handling
* Re-running a batch skips every stage with a marker; `--force <stage>` redoes it and every later stage. A killed task (Cloud Run retries = 2) restores the work dir from `pipeline/work/<id>/` and continues at the first stage without a marker.
* Model stages (classify, read, identity, resolve) are retried 3 times at stage level (20 s, 60 s back-off; finished pages are kept, only missing pages are called again). Inside the stages each page call already retries with back-off (classify: 3 tries, 2 s·k).
* Pages that still fail (classify `unresolved`, read `bedrock_incomplete`, identity error), and files whose object cannot be fetched, get a review record with `primary_reason: pipeline_error` (`reasons: pipeline_error:<stage>`); a file that already has a review record gets the reason added and leads with it. The run still ends `ok` (exit 0) so Cloud Run does not retry page-level failures; a stage that raises after its attempts ends the run `failed` (exit 1).
* `run_summary.json`: status, per-stage seconds/info, counts (pages by decider, read_pending, filing documents / linked / by_status), cost (ledger estimate vs `PIPELINE_MAX_USD` cap), errors, reference-data prefix, `code_version`.

## Reference data (no Metabase from Cloud Run)
`gs://clinical-infra-mrd-drive-mirror/ref/<yyyy-mm-dd>/` holds what the linker and filing need; `ref/LATEST` is a one-line file naming the prefix in use (`ref/2026-12-13/`). Files: `registry.csv` (resolver registry: individual_id,kx_uhid,old_kx_uhids,name,gender,age,hospital_uid), `visits.csv` (resolver visits), `uid_map.csv` (kx_uhid,individual_uid,member_uid,account_uid,membership_id), optional `nomember_map.csv`, `no_even_record.txt`, `dobmob.csv`, `cohort/` (kx_ip_admissions*, kx_discharge_summar*, kx_ot_notes*, even_membership*, even_programmes*, care_manager_calls*, surgery_cases*, surgery_recommendations*) and a free-form `MANIFEST.json` (export date, row counts, who ran it).
**Refresh (manual, a person with Metabase access, e.g. weekly and before any large batch):** export the same queries that produced `~/rcr/run-ehrc-v6/resolve/registry.csv`, `visits.csv`, `~/rcr/mrd_uid_map_*.csv`, `~/rcr/cohort/*_<date>.csv`, `nomember_*.csv`, `no_even_record_*.txt` on t4; `gsutil -m cp -r <dir> gs://clinical-infra-mrd-drive-mirror/ref/<date>/`; then write the new prefix into `ref/LATEST` last. Running batches keep the prefix they started with (it is in their `run_summary.json`).

## Trigger
mrd-intake writes `filed/summaries/<batch_id>.json` in the inbox bucket as its last step (after every file and the manifest are updated), so no change to intake is needed: Eventarc (object finalized, path `filed/summaries/*.json`) → Workflows `mrd-pipeline-trigger` → Cloud Run Admin API `jobs.run` with `--batch <id>`. A re-run of intake re-triggers the pipeline; lock + markers make that safe. Batches that intake left in `needs_attention` are still processed (intake's own statuses are only flags).

## Deploy (not done by the build; run after review)
1. No AWS keys. Bedrock auth is OIDC federation (`classifier/aws_federation.py`, `MRD_BEDROCK_AUTH=oidc` in the job): `mrd-pipeline@clinical-infra` impersonates `aws-access@even-prod`, mints an ID token (audience 588427270277), STS AssumeRoleWithWebIdentity -> `GCPBedrockRole` (ap-south-1). The ONE grant needed (even-prod IAM, Arnav): `roles/iam.serviceAccountTokenCreator` on `aws-access@even-prod.iam.gserviceaccount.com` for `mrd-pipeline@clinical-infra.iam.gserviceaccount.com`. Verify afterwards with `python -m classifier.aws_federation --smoke`. Service accounts `mrd-pipeline@clinical-infra` and `mrd-pipeline-trigger@clinical-infra`.
2. `deploy/deploy_pipeline.sh` (Cloud Build → Artifact Registry `mrd/mrd-pipeline:<sha>` → `gcloud run jobs replace deploy/mrd-pipeline.job.yaml`; `PRINT_ONLY=1` to preview). 4 vCPU / 16 GiB, task timeout 6 h, max retries 2.
3. `deploy/deploy_trigger.sh` (Workflow + Eventarc trigger). First try one batch by hand: `gcloud run jobs execute mrd-pipeline --region asia-south1 --args=--batch=<id>`.

## IAM
| Principal | Role | On |
|---|---|---|
| `mrd-pipeline@` | `roles/storage.objectViewer` | inbox bucket `clinical-infra-mrd-inbox` |
| `mrd-pipeline@` | `roles/storage.objectAdmin` (or objectCreator + objectViewer + a delete-capable custom role) | `clinical-infra-mrd-drive-mirror`; it writes and prunes only `filing-staging/*/batch-*`, `review/`, `pipeline/` (it never touches `objects/` or other runs) |
| `mrd-pipeline@` | `roles/aiplatform.user` | project (Vertex Gemini: titles, panel, identity, family check) |
| `mrd-pipeline@` | `roles/secretmanager.secretAccessor` | the two AWS secrets |
| `mrd-pipeline@` | `roles/logging.logWriter` | project |
| `mrd-pipeline-trigger@` | `roles/run.invoker` (jobs.run: `roles/run.developer`) | job `mrd-pipeline`; also `roles/workflows.invoker`, `roles/eventarc.eventReceiver` |
| GCS service agent of the inbox bucket | `roles/pubsub.publisher` | project (standard GCS → Eventarc setup) |
| deployer | `roles/cloudbuild.builds.editor`, `roles/artifactregistry.writer`, `roles/run.admin`, `roles/iam.serviceAccountUser` on both service accounts, `roles/workflows.editor`, `roles/eventarc.admin` | project |
Bedrock side (AWS): the federated `GCPBedrockRole` (session name `page-classifier`) needs `bedrock:InvokeModel` on the Sonnet 5.5 / Opus 5.5 inference profiles (as today).

## Known limits (see `.bc/REPORT.md`)
Only EHRC is enabled (`PIPELINE_HOSPITALS`). Names (`..._<seq>.pdf`), duplicate flags and cohort aggregates are computed over the documents of the batch only. The upload tool has no Drive folders, so folder-context linking is weaker than in the Drive runs. Reads and the Opus pass for handwritten / Kannada pages: only the `bedrock` reader runs in prod (`max_usd > 0`).

## Model routing (`classifier/run/routing.default.yaml`, override `ref/<date>/routing.yaml`)
Per stage (classify, read, extract, identity): `chain` of backends, per-page-type chains (`handwritten`, `kannada`), `fallback_on` (UNSURE/UNKNOWN/UNRESOLVED), `min_confidence`, and `shadow` backends. The default file is today's behaviour (classify: title_rule → panel; read/extract: sonnet, opus for handwriting / Kannada; identity: gemini); the stages keep their own code paths. `medgemma_c:<version>` / `medgemma_r:<version>` are stubs for the Modal endpoint (`MODAL_MEDGEMMA_URL`, one base, adapter by backend name) and are off unless `medgemma.enabled: true`. **Shadow mode** (`shadow: [medgemma_c:v1]`) runs after the stage on its finished pages, writes disagreements to `out/routing/shadow_<stage>.jsonl` (synced to `pipeline/work/<id>/`), and never changes the output. A MedGemma backend in a *primary* chain is refused at start-up (not wired yet); `routing.Router.run` is the tested fallback engine for that step. `run_summary.json` carries the active routing (source, digest, version, chains) and `counts.backends` (pages per backend per stage, versions).

## Object keys, folder context, file-set changes
Each file is keyed `<hospital name>/<batch>/<sha256[:12]>_<safe upload name>`: unique and stable, never taken from the manifest. The operator only defines a batch; the system identifies everything, so folder / upload name is never evidence and folder-family stays off. Downloads are retried 3x with back-off before a file becomes `object_missing` (pipeline_error record). If the batch's processable file set differs from the one the ingest marker recorded, the run restarts from ingest.
