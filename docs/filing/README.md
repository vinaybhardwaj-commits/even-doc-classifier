# Filing package (`file` stage)

`python -m classifier.run --source S --hospital EHRC|EHBR --out OUT --stages file [--objects-dir D] [--filing-dir LOCAL] [--filing-limit N]`

Runs only when named (never in the default stage list). Reads pipeline outputs only (classify/pages, ingest, resolve/results + visits, read/reads + pending, work/final_labels + titles); no model calls.
Without `--filing-dir` it writes to `gs://clinical-infra-mrd-drive-mirror/filing-staging/` (source bytes from `objects/<sha256>`, read-only). With `--filing-dir` it touches no GCS at all (dry run).

Per document (a page range of one scanned file; same segmentation as the read stage), under `filing-staging/<HOSP>/<individual_id | _unlinked>/<encounter_id | _no_admission>/`:
`<doc_id>.pdf` (exact page range), `<doc_id>.json` (metadata, `record_scans.schema.json`), `<doc_id>.text.json` (transcription, only once a page is read).
`doc_id` = `<sha256>:<first>-<last>`, 1-based inclusive pages. Per hospital: `manifest.jsonl`, `summary.json`, `index.csv` (MRD).

Rules: only `linked` documents get a patient path. A file the resolver linked but flagged `mixed_pages` is **held** (unlinked, reason `held:mixed_pages`). Standalone blank documents are not filed; blank pages inside a document stay in it.
`link.path` A = rungs R1/R2, B = R3 and later. `quality.cer_tier` is a proxy from read confidence, not a measured CER. Unread pages: `text_ref` null, `quality.read_pending` true; `--force file` after the read stage fills them.
Idempotent: paths are a function of the inputs, identical content is not rewritten, a document that moves (unlinked to linked, re-segmented, turned blank) has its old staged copy deleted. Writes and deletes only under `filing-staging/`.
