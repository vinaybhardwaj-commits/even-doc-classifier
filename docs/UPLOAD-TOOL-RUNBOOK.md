# MRD upload tool: runbook

Spec: `docs/UPLOAD-TOOL-SPEC.md`. Code: `upload/` (Cloud Run service `mrd-upload`), `intake/` (Cloud Run job `mrd-intake`), `mrdcommon/` (storage layer shared by both; added beyond the spec's directory list), `deploy/`.
All state is GCS JSON/JSONL in `gs://clinical-infra-mrd-inbox`. No patient data is in git; `pages.jsonl` and `filed/records/` hold identifiers and stay in GCS.

## Test locally (no GCP)
    uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements-dev.txt -r upload/requirements.txt -r intake/requirements.txt   # add -r requirements.txt for the whole-repo suite
    .venv/bin/python -m pytest -q tests/mrd     # upload, intake and sweeper tests (the whole repo: python -m pytest -q)
    .venv/bin/python -m tests.mrd.sim_local        # real server + in-memory GCS fake, 3-file batch with one duplicate, stubbed intake

## Deploy (V or Arnav; needs gcloud logged in with Editor on clinical-infra)
1. OAuth web client (Google Cloud console, APIs & Services, Credentials), type Web application, consent screen **Internal** (only even.in accounts can sign in; vendor/external accounts need the screen switched to External, the code path for them is already in place). Under **Authorised JavaScript origins** add the service URL (`https://mrd-upload-55cvpmu4jq-el.a.run.app`). No redirect URI and **no client secret is used or stored**: sign-in uses Google Identity Services ID tokens and the server verifies them with only the public client id. Note the client id.
2. Create the session signing key in Secret Manager (project `clinical-infra`), never displayed or pasted: `openssl rand -base64 48 | gcloud secrets create mrd-jwt-secret --project clinical-infra --data-file=-`. The runtime service account `mrd-upload@clinical-infra.iam.gserviceaccount.com` needs Secret Manager Secret Accessor on it (plus the bucket roles it already needs). Rotating `mrd-jwt-secret` (add a new version) signs everyone out once. Until the secret exists and the client id is set, the page shows "Sign-in is not switched on yet".
3. Deploy: `GOOGLE_OAUTH_CLIENT_ID=<id> deploy/deploy.sh` (runs the service as `mrd-upload@`; `--set-secrets` passes only `MRD_JWT_SECRET`).
4. `SERVICE_ORIGINS=<https://...run.app> deploy/bucket.sh` (idempotent: bucket, versioning, public access prevention, CORS for PUT).
5. Upload the allowlist (below), then open the service URL in a browser and use the "Sign in with Google" button. NOTE: browser sign-in needs the service reachable without an IAM invoker header (see the Owner items below); while it is IAM-only, `gcloud run services proxy mrd-upload --region asia-south1` serves it on localhost:8080, which is not a registered JavaScript origin, so sign-in does not work through the proxy.
The service is deployed with a public invoker (`--allow-unauthenticated`); the app does its own Google sign-in. Go-live items for Owner: runtime SA `mrd-filer@` for the job; Firestore and copying `filed/records` into `record_scans`; even-prod grants G1/G2.

## Add an operator
Edit and re-upload `config/allowlist.json` (service reloads it within 60 s):
    gcloud storage cp gs://clinical-infra-mrd-inbox/config/allowlist.json .
    # add {"email":"name@even.in","role":"scanner","site":"EHRC"}  (roles: scanner, reviewer, admin)
    # a vendor's Google account (any non-even.in address) must carry "external": true, e.g. {"email":"person@gmail.com","role":"scanner","site":"EHRC","external":true}
    # to switch someone off without deleting the row: "active": false
    gcloud storage cp allowlist.json gs://clinical-infra-mrd-inbox/config/allowlist.json
Versioning is on, so earlier lists are kept. Remove someone by deleting their entry or setting `"active": false` (must be the JSON boolean `false`; anything but `true` counts as off). To force everyone on an entry to sign in again, set `"sessions_valid_after": "<ISO time>"` on it (sessions issued before that time are refused; sign-out alone does not invalidate a copied cookie). Every API request re-reads the list (cached 60 s), so removal ends their session within about a minute.

## Sign-in rules
Google Identity Services: the page shows the Google button (popup mode, `hd=even.in` hint) with a per-page nonce from `GET /auth/config` (also set as a 10-minute signed HttpOnly SameSite=Strict `mrd_nonce` cookie); the page POSTs the returned ID token to `POST /auth/google/idtoken` (needs `X-Requested-With: mrd` and an `Origin` in `SERVICE_ORIGINS`). The server checks RS256 signature (Google JWKS, cached 1 h, refreshed on an unknown key id), issuer, audience = client id, exp/iat (60 s skew) and that the token nonce equals the cookie nonce, then issues a signed `mrd_session` cookie (HS256, audience `mrd-upload`, 8 h, `MRD_JWT_SECRET`). Rules, applied at sign-in and again on every request: email verified; an `@even.in` address must also carry Google's `hd=even.in` claim (a consumer account using an even.in address is refused); any other address must be on the allowlist with `"external": true`; everyone must be on the allowlist and not `active:false`. Posts from the page carry `X-Requested-With: mrd` (anything else gets 403). `DEV_TRUST_IAP_EMAIL=1` (local tests only) still trusts an `X-Dev-Email` header.

## Rerun a batch
    gcloud run jobs execute mrd-intake --region asia-south1 --args=<BATCH_ID> --wait
One file only: `--args=<BATCH_ID>,--sha256,<SHA256>`. Reruns overwrite `filed/records/<batch>/` and `work/intake/<batch>/` (bucket versioning keeps old versions). Exit code 2 means some files need attention.

## Second read (Bedrock host only)
The job is Gemini-only (`decided_by: gemini_only`) and lists undecided pages in `work/intake/<batch>/needs_second_read.jsonl`. On a Bedrock host with AWS profile `bedrock` and ADC for GCS:
    python -m intake.bedrock_pass <BATCH_ID> [--opus-model <id>]   # default global.anthropic.claude-opus-5-5, role session name page-classifier, no temperature parameter
This writes `second_read.jsonl` and rebuilds the batch's filing records (`readers_agree`, or `opus_adjudicator` when an Opus model is given and the readers disagree).

## Upload verification
Browsers PUT to a staging key `inbox/incoming/<batch>/<sha>-<attempt>.<ext>`; on `done` the server hashes the bytes, checks the file signature, then copies to `inbox/objects/<sha>.<ext>` (create-only). Staging objects are never deleted. Set `SERVICE_ORIGINS` (comma-separated, no trailing slash) on the service and use the same list for `bucket.sh`; the service refuses uploads while it is unset, and only ever hands GCS an origin from this list. Production lists the service URL only. Local origins exist only in dev: the service adds `http://localhost:8080` itself when `DEV_TRUST_IAP_EMAIL=1`, and a dev bucket needs its own CORS entry; never put localhost in the production values. Same-hash races between batches are decided by `inbox/claims/<sha>.json` (generation-matched; an unpromoted claim older than `CLAIM_STALE_MINUTES`, default 10, can be taken over; until then the other batch gets a "retry in a minute" and nothing is marked duplicate); the loser batch shows the file as already received (if the winner never promoted the object, the loser promotes it). Staging attempts are listed in each manifest's `attempts[]` for a later archive sweep. Authorization is left to Cloud Run IAM; the page authenticates with the session cookie.

## Layout in the bucket
`config/allowlist.json`; `inbox/index/...` (listing markers); `inbox/incoming/...` (staging); `inbox/objects/<sha256>.<ext>`; `inbox/batches/<batch>/manifest.json`; `work/queue/<batch>/<sha>.json`; `work/intake/<batch>/...`; `filed/records/<batch>/<doc_id>.json`; `filed/summaries/<batch>.json`.

## Vendored classifier
`intake/vendor/COMMIT` records the even-doc-classifier commit the title rule, catalogue and prompt were copied from. Refresh by copying `taxonomy/form_catalogue.csv`, `taxonomy/even_document_lexicon_l1.csv` and re-checking `classifier_v3.py` against `v3_tier.py`, `v3_readers.py`, `v3_final.py`.

## Review screen (/review)
Same service, same sign-in. Roles `reviewer` and `admin` in `config/allowlist.json` can open `/review`; `scanner` cannot.
- Reads `review/<hospital>/` records, `review/<hospital>/index/*.csv` and page images `review/pages/<sha>/<n>.jpg` from `gs://clinical-infra-mrd-drive-mirror` (env `MIRROR_BUCKET` to change).
- Writes only new objects under `review/decisions/` (create-only). The resolver reads them with `--decisions gs://clinical-infra-mrd-drive-mirror/review/decisions/`.
- The Cloud Run service account needs `storage.objectUser` on the mirror bucket and, for signed image URLs, `roles/iam.serviceAccountTokenCreator` on itself. Without that, pages load through `/api/review/image` instead.
- Records are built by `python -m classifier.review build` in even-doc-classifier.
