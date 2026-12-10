# MRD upload tool and intake pipeline: build spec v0.1 (10 Dec 2026)

Owner: Dr Vinay Bhardwaj. Handover to Arnav from 14 Dec 2026. Spec author: Claude (orchestrator). Builders work only from this file.

## Goal
Vendor scanning operators sign in with their own Google account (allowlisted), drop scanned files for EHRC patient records, and leave. Nothing else is asked of them (V ruling 10 Dec: "just drop files"). The system stores every file once, splits and classifies every page, reads the patient and admission identifiers off the pages, and produces a filing record per document, ready for Firestore when the even-prod grant lands.

## Hard constraints
1. GCP project `clinical-infra`, region `asia-south1`. Nothing is written to even-prod. No Firestore database exists in clinical-infra and we cannot create one yet (needs Owner): all state lives in GCS JSON/JSONL.
2. We cannot change any IAM policy (no Owner). Consequences: the Cloud Run service is deployed with IAM invoker required (not public); it runs as the default compute service account (already Editor in clinical-infra) because we cannot grant roles to `mrd-upload@`. Both are temporary and listed as go-live items.
3. No patient data in git, logs, error messages or test fixtures committed to git. Logs carry SHA-256 ids, batch ids and counts only.
4. No hard deletes anywhere. Superseded objects are left in place; a manifest marks them.
5. Python 3.12, FastAPI, google-cloud-storage, a single static HTML/JS page (no build step, no framework). Dockerfile for Cloud Run.

## Components
### A. `upload/` — Cloud Run service `mrd-upload`
- **Auth.** Google Identity Services sign-in in the page; the page sends the Google ID token on every API call; the server verifies it (audience = OAuth client id from env `GOOGLE_CLIENT_ID`) and checks the email against `gs://clinical-infra-mrd-inbox/config/allowlist.json` = `{"users":[{"email":"…","role":"scanner|reviewer|admin","site":"EHRC"}]}` (reloaded every 60 s). Unknown email → 403 with a plain message. Also accept Cloud Run's own IAM-authenticated requests for local testing behind `gcloud run services proxy` when env `DEV_TRUST_IAP_EMAIL=1` and header `X-Dev-Email` is set (dev only, off by default).
- **Batches.** `POST /api/batches` {site, note?} → batch id `B<yyyymmdd>-<6 base32>`; `GET /api/batches?mine=1`; `POST /api/batches/{id}/close`. A batch = one sitting at the scanner. Manifest at `inbox/batches/<id>/manifest.json`: operator email, site, note, opened/closed times, files[] {sha256, original_name, bytes, content_type, uploaded_at, status}.
- **Upload path.** Browser computes SHA-256 per file (Web Crypto, streaming in 8 MB chunks). `POST /api/batches/{id}/files` {sha256, name, bytes, content_type} → server checks `inbox/objects/<sha256>.<ext>` and the drive mirror `gs://clinical-infra-mrd-drive-mirror/objects/<sha256>.pdf`; if present returns `{"duplicate":true}`; else creates a GCS resumable upload session (server credentials, origin header set to the page origin) for `inbox/objects/<sha256>.<ext>` and returns the session URI. Browser PUTs chunks (8 MB) straight to that URI with retry/resume; then `POST …/files/{sha256}/done` → server verifies object size and md5/crc, records it in the manifest, emits a work item.
- **Allowed types.** PDF, JPEG, PNG, TIFF. Max 1 GB per file. Anything else rejected in the page and the server.
- **Page.** One screen: sign-in; current batch with drop zone and "Add files"; per-file progress bar, duplicate badge, retry; "Finish batch" button; a list of the operator's last 20 batches with per-batch counts (received / processed / needs attention). Works on a Windows PC in Chrome at 1366×768. Plain words, no jargon. No patient data shown to scanners beyond file names they uploaded.
- **Reviewer view** (role reviewer/admin): list of batches across operators and the per-document results (class, UHID found or not, admission matched or not, flags). Read-only in v0.

### B. `intake/` — Cloud Run job `mrd-intake`
Triggered by the service after `close` (Cloud Run Jobs execute API with the batch id as an arg) and runnable by hand.
1. For each file in the batch: render every page (PyMuPDF, 150 dpi, JPEG q80, long side ≤ 1400 px) to `work/intake/<batch>/<sha256>/p<NNN>.jpg`.
2. Classify every page with the existing v3 logic imported from `even-doc-classifier` (vendored copy under `intake/vendor/` with its commit hash): title rule against `form_catalogue.csv`, then Gemini (Vertex, clinical-infra). The Sonnet second reader and the Opus referee run outside GCP (Bedrock) for now: the job writes `work/intake/<batch>/needs_second_read.jsonl` for pages without a title-rule decision; a separate script `intake/bedrock_pass.py` (run on a Bedrock host) completes them. The job must work end to end without Bedrock (Gemini-only result, marked `decided_by: gemini_only`).
3. Extract per page, with Gemini, a small JSON: `uhid` (EHRC UHID pattern, digits only as printed), `ip_number`, `admission_date`, `discharge_date`, `printed_title`, `is_blank`. Store in `work/intake/<batch>/pages.jsonl` (this file contains identifiers: it stays in GCS only).
4. Split each file into documents (use `even-doc-classifier/classifier/segment.py` when it exists; until then one document per file).
5. Write one filing record per document to `filed/records/<batch>/<doc_id>.json`: doc_id (sha256 + page range), source batch, operator, site, pages, lexicon class, form code, uhid (consensus over pages; flag `uhid_conflict` if more than one), admission dates, decided_by, flags (blank pages, low agreement, no_uhid), created_at. These are the future Firestore `record_scans` documents; keep field names snake_case and stable.
6. Update the batch manifest statuses and a batch summary `filed/summaries/<batch>.json` (counts only).

### C. `config/` and `deploy/`
- `deploy/deploy.sh`: builds with Cloud Build, pushes to Artifact Registry repo `mrd`, deploys `mrd-upload` (asia-south1, min 0, max 3, memory 1Gi, `--no-allow-unauthenticated`) and the job `mrd-intake` (memory 4Gi, cpu 2, timeout 3600 s). Bucket creation `clinical-infra-mrd-inbox` (asia-south1, uniform access, public access prevention enforced, versioning on, CORS for the service origin on PUT) is a separate idempotent `deploy/bucket.sh`.
- Go-live items that need Owner (do NOT attempt): make the service reachable by allowlisted vendor accounts (public invoker + app-level auth, or IAP), switch runtime SA to `mrd-upload@`/`mrd-filer@`, create Firestore and copy `filed/records` into `record_scans`, even-prod grants G1/G2.

## Tests (must pass before handing back)
- Unit: token verification and allowlist (fake tokens via injected verifier), batch id format, manifest updates, duplicate detection, type/size rejection, filing-record builder (uhid consensus and conflict flag), page-JSON parser tolerant of model chatter.
- Integration (local, no GCP): run FastAPI with an in-memory GCS fake; simulate a batch of 3 files including one duplicate.
- Dry run against GCP is done by the orchestrator, not by the builder.

## Output
Code under `upload/`, `intake/`, `deploy/`, tests under `tests/`, `docs/UPLOAD-TOOL-RUNBOOK.md` (how V or Arnav deploys, adds an operator to the allowlist, reruns a batch). Commit on the branch given in the brief. Report: what was built, test command and result, open questions. Cap 300 words.
