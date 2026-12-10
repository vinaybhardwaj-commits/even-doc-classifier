# EHRC paper v4: untitled pages re-read by the vision panel (10 Dec 2026)

The 6,402 EHRC pages without a usable printed title were re-classified with the 9-model panel and the 142-form catalogue. The 37,199 title-rule pages are unchanged. Labels: gs://clinical-infra-mrd-drive-mirror/work/v4/final_labels_v4.jsonl (43,601 pages). Scripts: classifier/panel/panel_run.py, assemble.py.

| How decided | Pages | Expected accuracy (200-page replay) |
| --- | --- | --- |
| Printed title (unchanged) | 37,199 | 97% |
| Cheap tier, >= 80% of 7 models agree | 3,092 | 95.5% |
| Full panel, >= 60% of 9 agree | 1,144 | 96.4% |
| No 60% majority: Opus's vote | 2,166 | 92.1% |

Escalation ran higher than on the 200-page sample: 52% of untitled pages went to Sonnet and Opus (sample: 33%), and 34% ended on Opus's vote (sample: 19%). Real untitled pages are harder than the answer-key sample.

951 of 6,402 untitled pages changed form vs v3. Main moves: pages v3 called blank now get their form (blank is a flag, not a type), and the 8 new forms take pages from generic buckets:

| v3 -> v4 | Pages |
| --- | --- |
| BLANK_OR_STRUCK_THROUGH -> INVESTIGATION_LOG | 132 |
| HANDWRITTEN_NOTE_UNTITLED -> INVESTIGATION_LOG | 61 |
| INPATIENT_CHECKLIST -> INVESTIGATION_LOG | 58 |
| ER_ASSESSMENT_AND_OBSERVATION -> ER_INITIAL_ASSESSMENT_DISCHARGE | 55 |
| OPD_RECORD -> CROSS_CONSULT_REPLY | 36 |
| HANDWRITTEN_NOTE_UNTITLED -> CROSS_CONSULT_REPLY | 34 |
| EMR_PRINTOUT_CONTINUATION -> DISCHARGE_SUMMARY | 34 |
| BLANK_OR_STRUCK_THROUGH -> REGULAR_DRUG_PRESCRIPTIONS | 32 |
| HANDWRITTEN_NOTE_UNTITLED -> OPERATIVE_NOTE_HANDWRITTEN | 30 |
| BLANK_OR_STRUCK_THROUGH -> IV_INFUSION_THERAPY | 26 |

Level-1 shifts across all 43,601 pages: PATIENT_CHART +310, BLANK -215, CLINICAL_NOTES -172, PROCEDURE_RECORD +52, ADMIN_RECORD -46, DISCHARGE_SUMMARY +45.

Cost (tokens measured per page x list prices): about $270. Verified prices (Gemini flash/flash-lite, Kimi, Qwen3-VL, Gemma 3, Mistral Large 3): about $156. Unverified prices (Nova Pro, Sonnet 5.5, Opus 5.5): about $112.

Open: INVESTIGATION_LOG took 251 pages in one run; spot-check it before relying on it. Blank flags for these pages come from the blank vote, still to be run.
