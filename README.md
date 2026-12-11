# even-doc-classifier

Universal classifier for Even patient documents: every uploaded file in Firestore (`all_documents`, about 2.6M) and every scanned paper page (EHRC MRD, 43,601 pages so far) gets one class from the Even document lexicon.

Owner: Dr Vinay Bhardwaj. Patient data never enters this repo. Models that may see documents: Vertex Gemini (clinical-infra, asia-south1) and AWS Bedrock Claude/Qwen (profile `bedrock`).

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

Split out of `even-mrd` (last shared commit d15623d), which keeps the Drive mirror, filing and upload-tool code.

## Patient-link resolver (`classifier/resolver`)
`python -m classifier.resolver run-batch --files f.jsonl --identity id.jsonl --registry reg.csv --visits visits.csv --out-dir out [--pages pages.jsonl] [--labels labels.jsonl] [--cap-usd 5] [--pages-dir PNGs] [--objects objects.jsonl --bucket B] [--offline]`
runs the ladder R1 floor, R2 scored, R3 issuer-aware re-read (Sonnet), R4 Opus + R5 Gemini on page images, FAMILY (folder family), R6 unresolved. A USD cap stops model calls; answers are cached per file in `<out>/state`, so re-running the same command resumes and only pays for what is missing. `--offline` replays from caches with no model calls. `sheet` writes the Pages / Patients / Unlinked / Method workbook; `calibrate` reports precision and recall per rung. Behaviour looser than the reviewed defaults (folder family, name + date R4 candidates, extra re-read pages, single-admission match, `r4_max_candidates` 4 instead of 3) is in `config.BATCH_PROFILE` and used only by `run-batch`.
