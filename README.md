# even-doc-classifier

The single repo for the BioArtefact classifier and the EHRC MRD scanned-records pipeline. Every uploaded file in Firestore (`all_documents`, about 2.6M) and every scanned paper page (EHRC MRD, 43,601 pages so far) gets one class from the Even document lexicon; scanned records are mirrored from Drive, uploaded through the MRD upload tool, classified, linked to a patient and filed.

Owner: Dr Vinay Bhardwaj. Patient data never enters this repo. Models that may see documents: Vertex Gemini (clinical-infra, asia-south1) and AWS Bedrock Claude/Qwen (profile `bedrock`).

**One repo since 14 Dec 2026:** `even-mrd` was merged in with its full history (its main was 597609c); `even-mrd` is archived and points here. Most of its files kept their paths, so `git log -- <path>` shows both histories; for the moved ones (`common/` is now `mrdcommon/`, its tests are in `tests/mrd/`) add `--follow`.

## Layout
| Path | What | Runs as |
| --- | --- | --- |
| `classifier/` | Page classification, readers, patient-link resolver, filing, one-command pipeline (`python -m classifier.run`) | Cloud Run job `mrd-pipeline` (`Dockerfile`, `deploy/deploy_pipeline.sh`, `deploy/mrd-pipeline.job.yaml`), started by Eventarc -> Workflows (`deploy/deploy_trigger.sh`, `deploy/pipeline_trigger_workflow.yaml`) |
| `upload/` | MRD upload tool: Google sign-in, batches, `/review` screen | Cloud Run service `mrd-upload` (`upload/Dockerfile`, `deploy/deploy.sh`) |
| `intake/` | Intake: render, segment, classify (vendored classifier copy in `intake/vendor/`, pinned by `intake/vendor/COMMIT`), file | Cloud Run job `mrd-intake` (`intake/Dockerfile`, `deploy/deploy.sh`) |
| `mrdcommon/` | GCS / in-memory store shared by `upload` and `intake` (was `common/` in even-mrd) | inside both images |
| `mrd/` | Drive mirror (`mirror.py`), Drive sweeper (`drive_sweep.py`), vendor labels, baseline eval, v2 page classifier job (`mrd/job/`) | sweeper: launchd on the hospital Mac (`deploy/sweep_launchd.plist.tmpl`, `docs/DRIVE-SWEEP-RUNBOOK.md`); `classify-v2` image (`mrd/job/cloudbuild.yaml`) |
| `taxonomy/` | Lexicon, 78-code document-type taxonomy, form catalogue v1.4, form guide, linking rubric | data |
| `deploy/` | All deploy scripts (`deploy.sh` + `bucket.sh` for upload/intake, `deploy_pipeline.sh` + `deploy_trigger.sh` for the pipeline) | |
| `docs/` | Pipeline, filing contract, upload-tool spec and runbook, Drive-sweep runbook, hospital notes | |
| `tests/` | Classifier and pipeline tests; `tests/mrd/` holds the upload, intake, deploy and sweeper tests | `python -m pytest -q` |
| `batch/`, `results/`, `sql/` | One-off batch scripts, dated results, Metabase SQL | |

Redeploy from this repo (run from the repo root, `clinical-infra`, asia-south1): upload + intake `GOOGLE_OAUTH_CLIENT_ID=<id> SERVICE_ORIGINS=<url> deploy/deploy.sh`; pipeline job `deploy/deploy_pipeline.sh`; trigger `deploy/deploy_trigger.sh`; classify-v2 image `gcloud builds submit . --config mrd/job/cloudbuild.yaml --project clinical-infra --region asia-south1`.

## Lexicon
| File | What |
| --- | --- |
| `taxonomy/even_document_lexicon_l1.csv` | 24 Even-wide classes (v1.1: IMAGING split into RADIOLOGY_IMAGE, CLINICAL_PHOTO, NON_MEDICAL), folded from monorepo `medicalpb.MedicalDocumentType` (38 values), with Firestore counts |
| `taxonomy/even_document_lexicon_l2_ehrc_paper.csv` | EHRC printed paper forms mapped to level 1 |
| `taxonomy/form_catalogue.csv` | 134 EHRC paper forms with title variants and untitled-page cues |
| `taxonomy/form_catalogue_v1.4.csv` | Catalogue v1.4: v1.3.1 plus 11 EHBR forms and 64 EHBR-only title variants (`hospital_title_variants`; used with `load_title_map(CAT_CSV_V14, hospital="EHBR")`). Built by `classifier/catalogue_v14.py`; see `taxonomy/CHANGELOG_catalogue_v1.4.md` |
| `classifier/build_lexicon.py` | Rebuilds the two lexicon CSVs |

## Pipeline
| Script | Role |
| --- | --- |
| `classifier/v3_readers.py` | Page readers: gemini, sonnet, qwen; `--vocab forms` (paper catalogue) or `--vocab l1` (lexicon) |
| `classifier/v3_adjudicate.py` | Opus referee when the two readers disagree (paper) |
| `classifier/v3_tier.py`, `v3_render.py`, `v3_final.py`, `v3_score.py` | Paper run: printed-title rule, render, assemble, score against the answer key |
| `classifier/u_sample.py`, `u_score.py`, `u_adjudicate.py` | Uploads: sample Firestore documents, score against stored types, blind Opus referee |
| `classifier/poc_sample.py`, `poc_score.py` | 10k proof of concept on TC_DOCS, OTHER and MULTIPLE |

## Results so far (9 Dec 2026)
- 10k proof of concept on TC_DOCS / OTHER / MULTIPLE ([results/POC-10K-2026-12-09.md](results/POC-10K-2026-12-09.md)): readers agree on 94.1%; TC_DOCS is 48.9% patient clinical photos and 17.3% lab reports; 99.6% of OTHER has a real class; 97% of MULTIPLE files hold several document classes.
- EHRC paper, 43,601 pages: about 95.6% right when filed automatically (title rule 97%, agreed readers 85% on untitled pages), Opus decides the 2.6% where readers disagree.
- Uploads, 1,404 sampled files: the two readers agree on 92.8%; where they agree they are right 98% of the time; stored Firestore types are right 79% by volume.

Split out of `even-mrd` on 9 Dec 2026 (from d15623d) and merged back with it on 14 Dec 2026. The frozen classifier copies even-mrd kept under `mrd/` were dropped in the merge; `classifier/` is the only copy.

## Patient-link resolver (`classifier/resolver`)
`python -m classifier.resolver run-batch --files f.jsonl --identity id.jsonl --registry reg.csv --visits visits.csv --out-dir out [--pages pages.jsonl] [--labels labels.jsonl] [--cap-usd 5] [--pages-dir PNGs] [--objects objects.jsonl --bucket B] [--offline]`
runs the ladder R1 floor, R2 scored, R3 issuer-aware re-read (Sonnet), R4 Opus + R5 Gemini on page images, FAMILY (folder family), R6 unresolved. A USD cap stops model calls; answers are cached per file in `<out>/state`, so re-running the same command resumes and only pays for what is missing. `--offline` replays from caches with no model calls. `sheet` writes the Pages / Patients / Unlinked / Method workbook; `calibrate` reports precision and recall per rung. Behaviour looser than the reviewed defaults (folder family, name + date R4 candidates, extra re-read pages, single-admission match, `r4_max_candidates` 4 instead of 3) is in `config.BATCH_PROFILE` and used only by `run-batch`.
