# R8 inputs (14 Dec 2026)
FOUND (path: rows)
- ~/rcr/final_labels.jsonl: 19,980 ; ~/rcr/run-ehrc-v6/classify/pages.jsonl (pipeline pages, with decided_by); both fed to `form` (83,561 pipeline pages)
- ~/rcr/teach/out_01..57.jsonl: 139,349 reads (bedrock-sonnet 78,246; max-sonnet 40,665; max-opus 17,367; zen-sonnet 2,504; bedrock-opus 402; strip 90)
- ~/rcr/xl/mrd_kx_registry_1211.csv: 447,702 registrations ; ~/rcr/cohort/kx_ip_admissions_1212.csv: 4,372 ; kx_discharge_summary_records_1212.csv: 4,292
- ~/rcr/key_opus.jsonl: 230 ; key_ids.txt: 200 ; exclusion: ~/rcr/medgemma/exclusion/exclusion_list.json (+ EHBR blind v2 files)
MISSING (run without)
- Review decisions (GCS review/decisions/): gsutil "Reauthentication required". ~/rcr/adj*/decisions*.jsonl are identity adjudications, not form reviews; not used.
- Blank-run votes, segment output, ink.jsonl: no files found, so blank and continuation sources are empty.
- Even DDI vocabulary and CDMSS lab definitions: repos found (~/dev/even-ddi-kb, ~/repos/Even-CDMSS) but no one-name-per-line vocab export; medicines/labs verified = 0.
- Rendered r6 images (Modal volume): not fetched (no GPU/Modal use after the gate).
