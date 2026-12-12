# Applying a filing run to even-prod (run-20261212b)

Rules for the applier. Everything is driven by `manifest.jsonl`: apply only the documents whose `status` is `filed`.

1. **Apply only the filed set.** For each manifest row with `status == "filed"`: upload the PDF at `upload_uri` / `object` (it sits under `gcs/members/<individual>/mrd_scans/...` in this run folder), write the A record under `firestore/A/`, and write the C events under `firestore/C/`. Nothing else goes to even-prod.
2. **Never apply these folders / files:**
   - `_unlinked/` (documents with no patient link; they are review items),
   - `_no_even_record/` (the patient has no Even individual; list in `no_even_record.csv`),
   - `_unmapped/` (linked patients with no Even id row; empty in run b, but skip it if it appears),
   - `firestore/no_membership/` (audit-only C files for patients that have an Even individual but no account / member),
   - `firestore/preview_only/` (B records: Even's trigger on A writes B, we never apply them),
   - `text/` (page text sidecars).
3. **no_membership PDFs sit under `gcs/members/<individual>/` too.** There is no `_no_membership` folder: those PDFs have no A record and no manifest row with `status == "filed"`. Do not copy `gcs/` wholesale; copy only the objects named by filed rows. Pulse cannot show a document without an A record in accounts/members, so these documents are staged for when the patient gets a membership.
4. **Re-merge freshness.** `manifest.jsonl`, `summary.json` and `index.csv` are written by `--shard merge` after the 8 shards. If a shard is re-run, re-run the merge before applying.
5. **Read status.** `read_pending: true` documents are filed without extracted fields; they are refilled by a later read pass (handwritten / Kannada pages wait for the Opus pass).
