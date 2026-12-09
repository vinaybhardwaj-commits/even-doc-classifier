# even-mrd

Even Hospital Race Course Road (EHRC) medical-records pipeline: scanned paper records from the vendor are mirrored from Google Drive into GCP (`clinical-infra`), every page is classified into the MRD document-type taxonomy, and filed records are indexed for Pulse and the other Even apps.

Owner: Dr Vinay Bhardwaj. Runs in GCP project `clinical-infra` (asia-south1). Patient data never enters this repo.

| Path | What |
| --- | --- |
| `mrd/mirror.py` | Drive → `gs://clinical-infra-mrd-drive-mirror` copy, objects named by SHA-256, resumable manifest |
| `mrd/label.py` | Vendor file names → taxonomy codes (weak labels) |
| `mrd/eval_baseline.py`, `mrd/score.py` | Baseline document-level classifier eval and scorer |
| `taxonomy/` | 78-code document-type taxonomy and linking rubric |

Baseline (9 Dec 2026, 675 labelled documents, 37 types, first 3 pages, Vertex asia-south1): gemini-3.5-flash 78.2% top-1, 86.8% top-2, 92.0% family-level.

**Classifier moved (9 Dec 2026):** the readers, adjudicators, lexicon and scoring now live in the private repo `vinaybhardwaj-commits/even-doc-classifier`. Copies here stay frozen at d15623d; new classifier work happens there.
