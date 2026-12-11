# Batch pipeline (`classifier/pipeline/`)

One command classifies a batch of mirrored files, page by page, and can be re-run at any point to resume.

```
python -m classifier.pipeline run --batch-dir DIR --manifest M.jsonl [--stages fetch,route,...] \
    [--regions asia-south1,asia-southeast1] [--concurrency 32] [--title-workers 16] [--min-mem-gb 4] [--key-n 200] [--bucket B]
```

Default stages: `fetch route titles tier panel escalate assemble novelty`. `key` (blind Opus accuracy check) runs only when named.
Stages always run in pipeline order. Every stage skips work already present in its output, so a killed run is resumed by repeating the command.
Torn last lines in a JSONL are ignored and that row is redone.

## Setup
- Python env with `requirements.txt` (use the venv that has pymupdf, boto3, google-genai, google-cloud-storage).
- `GOOGLE_APPLICATION_CREDENTIALS` for GCS and Vertex (project `clinical-infra`).
- `AWS_CONFIG_FILE` with two profiles whose `credential_process` assumes the right session name:
  `bedrock` (session `page-classifier`: the seven cheap models, Sonnet, Opus) and `form-novelty` (session `form-novelty`: title proposals; the stage checks the STS ARN ends in `/form-novelty` and stops otherwise).
- Manifest rows (mirror manifest): `{"status": "uploaded"|"exists", "sha256", "object", "kind"}`. Other statuses are ignored.

## Stages and outputs (all under `--batch-dir`)
| # | Stage | Output | Notes |
|---|---|---|---|
| 1 | fetch | `objects/<sha256>`, `route_manifest.jsonl` | Downloads to `.part`, then renames. Existing objects are not fetched again. Only objects on disk go to route; failed downloads and rows with a non-hex sha256 are reported, and the same command retries them. |
| 2 | route | `routed/route.jsonl`, `routed/pages/<id>.png` | `classifier.ingest.format_router`. Skipped if every manifest sha is already in `route.jsonl`. Quarantined objects are counted in the report. |
| 3 | titles | `titles.jsonl` | Gemini catalogue reader. Pages split by `crc32(id) % n_regions`, so no page is ever sent to two regions. Error and missing pages are retried, max 3 passes. Pages still unread go to the panel untitled. |
| 4 | tier | `tier1.jsonl`, `tier2_ids.txt` | Printed title in the catalogue (`title_map`, catalogue in `taxonomy/`) decides tier 1. `NOT_A_FORM_TITLE` never decides. |
| 5 | panel | `panel/cls_<model>.jsonl` | 7 cheap models (gflash, glite, kimi, qwen3vl, gemma3, mistral3, novapro) on tier 2. |
| 6 | escalate | `escalate_ids.txt`, `panel/cls_sonnet.jsonl`, `panel/cls_opus.jsonl` | Tier-2 pages where fewer than 80% of the 7 cheap models agree. |
| 7 | assemble | `final_labels.jsonl`, `report.json` | See below. |
| 8 | novelty | `title_proposals.jsonl` | Opus proposals for unknown printed titles. Never edits the catalogue; merge by hand with `classifier/catalogue_v13.py`. |
| 9 | key | `key/key_opus.jsonl`, `key_score.json` | Optional. |

### Page id
`<sha256>_<index:04d>` = the file stem in `routed/pages/`. `index` is the 0-based page number inside the object.
`final_labels.jsonl` rows: `{id, sha256, page, form_code, decided_by, agreement}`; `page` is that integer index.

### Decision rule (assemble)
- `title_rule`: printed title is in the catalogue. agreement 1.0.
- `panel_cheap`: top valid answer has >= 0.8 of the 7 cheap models.
- `panel_full`: else top answer has >= 0.6 of all 9 models (cheap + Sonnet + Opus).
- `opus_vote`: else Opus's valid answer.
- `panel_fallback`: Opus gave no valid answer; plurality of the rest, only when at least 5 of the 9 models gave a valid vote. `unresolved`: fewer than that (form_code null, not counted as labelled).
- Agreement is votes / models asked. An error row is never a vote but stays in the denominator.
`report.json`: pages, labelled, unlabelled, counts by `decided_by`, per-stage info (missing votes, quarantine reasons, novelty cost).

### Novelty filter
A printed title is proposed when it is not in the catalogue map (so not letterhead either), appears on >= 2 pages and has >= 10 characters. Short titles (<= 6 words) naming a hospital or company (HOSPITAL, HEALTHCARE, PVT, LTD, CLINIC, www/.com) are treated as a new letterhead and skipped. Up to 4 sample pages go to Opus with the Gemini codes.

### Key
Sample is stratified: half `title_rule`, the rest across the other `decided_by` values in proportion (at least 1 each); seed fixed. Opus labels blind (same catalogue prompt, no hints). `key_score.json` gives correct/n and a Wilson 95% CI per `decided_by`. `panel_full`, `opus_vote` and `panel_fallback` are flagged `independent: false`: Opus is one of their voters.

## Resource rules
- **Session check**: panel, escalate and key refuse to start unless the STS ARN of profile `bedrock` ends in `/page-classifier`.
- `key` uses `--concurrency`.
- **Global call budget**: `--concurrency 32` in-flight panel calls in total across all models (not per model). 7 models x 16 workers each OOM-killed a 45 GB host.
- **Memory guard**: no new call starts while `MemAvailable` < `--min-mem-gb` (default 4).
- Titles run `--title-workers` calls per region.

## Bedrock rules
Profiles `bedrock` / `form-novelty`; one system prompt string, identical on every call, with `cachePoint` as the last system item; no `temperature` for Anthropic models; Claude `maxTokens` = 600 (120 truncated Opus JSON: 1,876 failures on 10 Dec 2026).

## Costs seen (Race Course Road, 19,668 pages, 10-11 Dec 2026)
- Titles (Gemini 3.5 Flash): about $0.002 per page.
- Title proposals (Opus, 135 unknown titles): about $5 per 135 titles (`results/RCR-2026-12-10.md` records $10.2 for the whole title-mapping exercise).
- Result: title rule 78.8% of pages; cheap panel 1,987; full panel 763; Opus vote 1,414.

## Known limits
- Pages that fail the title reader 3 passes are classified by the panel without a title (lower accuracy).
- A page that fails 3 passes for a model has no vote from it; a page with no valid votes is `unresolved`.
- The key's Opus is also a panel voter, so `panel_full` / `opus_vote` accuracy is not independently measured.
- `form_code` values come from the catalogue; a bare "Consent" title no longer decides a form (v1.3.1), so a catalogue change needs a re-run of the labels made under the old one.
- Quarantined objects (encrypted, corrupt, too many pages) produce no pages and no labels.
- Title proposals suggest catalogue changes only; a human merges them.
- Tests use fakes; the real GCS, Vertex and Bedrock paths (`backends.py`) are not exercised by the test suite.
