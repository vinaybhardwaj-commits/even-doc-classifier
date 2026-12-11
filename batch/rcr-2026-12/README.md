# Race Course Road batch and patient sheet (10-11 Dec 2026)

One-off scripts used on t4 (~/rcr) to classify the RCR Drive batch, read patient identity and build the MRD patient sheet. Kept for provenance. They are being folded into the classifier pipeline (cls-pipeline-build) and the patient matcher (identity-match-build); use those once merged.

- fetch_new.py, tierize.py, assemble.py, finish*.sh: page classification run (title rule, panel, Opus)
- title_proposals.py: unknown-title collection for catalogue v1.3
- id_extract.py, id_extract2.py, start_id*.sh, stop_id.sh: patient identity read (page 1, then pages 1-3 for unlinked files)
- build_xlsx.py: link rule (exact UHID, unique person, name agrees, relationship names never auto-link), admission match, Excel build

No patient data is stored here. Outputs live in gs://clinical-infra-mrd-drive-mirror/work/.
