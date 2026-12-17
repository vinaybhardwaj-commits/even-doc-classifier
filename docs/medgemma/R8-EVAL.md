# R8 report — training, scorecard, promotion (Sonnet 5.5, claude-sonnet-5-5)
## Cost (mrd-* apps only, list price, unverified)
Training mrd-medgemma-train H100 15,259 s (4.24 h) ~USD 16.8; inference mrd-medgemma A100 (r7 on EHBR v2 506 s, r8 two passes 239+232 s) ~USD 2.7; mrd-render/check CPU <1. Total ~USD 20 of the USD 50 cap. First r8 inference pass was wasted (my parser bug, ~USD 1, fixed in r8_eval.py).
## Training
cls8 set: train 11,850, val 525, 83 codes, 624 blank rows, title-masked 5,870; 12,375 rows, 0 missing images; init ft/26b-r7, lr 3e-5, 1 epoch, 740 steps, call fc-01M9Z7F58P6ESW4E5CNZHWHFQA. Exclusion guard passed; key pages measured only.
## Scorecard (EHRC blind 200, EHBR v2 196 decided rows; truth = Opus blind keys)
Panel = pipeline: same artifact (classify/pages.jsonl / manifest form_code), shown as one column. Panel labels include an Opus vote, so it is a favourable baseline. Round 7 on EHBR v2 was run by me this round (50 of the 51 earlier "clean" pages were a different set).
## Slices (acc|answered / UNSURE / blank recall)
| slice | n | r8 | r7 | panel/pipeline |
|---|---|---|---|---|
| EHRC all | 200 | 78.5% / 0.0% / 5/11 (n=200) | 84.7% / 2.0% / 0/11 (n=200) | 95.0% / 0.0% / 6/11 (n=200) |
| EHRC titled | 96 | 91.7% / 0.0% / 0/4 (n=96) | 92.6% / 1.0% / 0/4 (n=96) | 93.8% / 0.0% / 0/4 (n=96) |
| EHRC untitled | 104 | 66.3% / 0.0% / 5/7 (n=104) | 77.2% / 2.9% / 0/7 (n=104) | 96.2% / 0.0% / 6/7 (n=104) |
| EHBR all | 196 | 84.7% / 0.0% / 9/9 (n=196) | 78.3% / 10.7% / 5/9 (n=196) | 93.9% / 0.0% / 7/9 (n=196) |
| EHBR titled | 110 | 94.5% / 0.0% / 1/1 (n=110) | 83.0% / 3.6% / 0/1 (n=110) | 97.3% / 0.0% / 0/1 (n=110) |
| EHBR untitled | 86 | 72.1% / 0.0% / 8/8 (n=86) | 71.0% / 19.8% / 5/8 (n=86) | 89.5% / 0.0% / 7/8 (n=86) |
| both all | 396 | 81.6% / 0.0% / 14/20 (n=396) | 81.7% / 6.3% / 5/20 (n=396) | 94.4% / 0.0% / 13/20 (n=396) |
| both titled | 206 | 93.2% / 0.0% / 1/5 (n=206) | 87.6% / 2.4% / 0/5 (n=206) | 95.6% / 0.0% / 0/5 (n=206) |
| both untitled | 190 | 68.9% / 0.0% / 13/15 (n=190) | 74.7% / 10.5% / 5/15 (n=190) | 93.2% / 0.0% / 13/15 (n=190) |

Global gates (both hospitals): FAIL - EHRC untitled acc|ans 66.3% < panel 96.2%; EHRC blank recall 5/11 < panel 6; EHRC all dropped 6.2 pt vs r7; EHRC untitled dropped 10.9 pt vs r7; EHBR untitled acc|ans 72.1% < panel 89.5%

## Per page type (pooled over both keys; truth code)
| page type | n (EHRC/EHBR) | r8 acc\|ans | r7 | panel | r8 UNSURE | verdict |
|---|---|---|---|---|---|---|
| CONSENT_PROCEDURE_TREATMENT | 38 (19/19) | 76% | 88% | 100% | 0% | KEEP-PANEL |
| CONSENT_HOSPITALIZATION | 34 (10/24) | 74% | 83% | 100% | 0% | KEEP-PANEL |
| DISCHARGE_SUMMARY | 23 (23/0) | 74% | 73% | 96% | 0% | KEEP-PANEL |
| ID_DOCUMENT_COPY | 23 (8/15) | 100% | 95% | 100% | 0% | KEEP-PANEL |
| BLANK_OR_STRUCK_THROUGH | 20 (11/9) | 70% | 26% | 65% | 0% | KEEP-PANEL |
| INVESTIGATION_LOG | 16 (0/16) | 100% | 80% | 100% | 0% | KEEP-PANEL |
| CONSENT_ANAESTHESIA | 13 (5/8) | 100% | 92% | 100% | 0% | KEEP-PANEL |
| INTAKE_OUTPUT_CHART | 13 (0/13) | 92% | 85% | 100% | 0% | KEEP-PANEL |
| DISCHARGE_HANDOVER_FORM | 11 (5/6) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| HANDWRITTEN_NOTE_UNTITLED | 10 (4/6) | 50% | 88% | 90% | 0% | KEEP-PANEL |
| REGULAR_DRUG_PRESCRIPTIONS | 9 (6/3) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| FACESHEET | 9 (4/5) | 100% | 89% | 100% | 0% | KEEP-PANEL |
| PATIENT_RIGHTS_RESPONSIBILITIES | 9 (5/4) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| SEPARATOR_OR_NON_RECORD | 9 (8/1) | 44% | 100% | 89% | 0% | KEEP-PANEL |
| ER_ASSESSMENT_AND_OBSERVATION | 9 (4/5) | 33% | 29% | 78% | 0% | KEEP-PANEL |
| DISCHARGE_CLEARANCE_SLIP | 8 (5/3) | 100% | 88% | 100% | 0% | KEEP-PANEL |
| WARD_DRUG_CHART | 8 (4/4) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| CONSENT_HIV_TESTING | 7 (2/5) | 86% | 100% | 100% | 0% | KEEP-PANEL |
| SURGERY_CLEARANCE_SLIP | 7 (3/4) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| ADMISSION_SLIP | 6 (6/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| ROOM_READINESS_CHECKLIST | 6 (3/3) | 83% | 60% | 100% | 0% | KEEP-PANEL |
| EMR_PRINTOUT_CONTINUATION | 6 (2/4) | 0% | 20% | 33% | 0% | KEEP-PANEL |
| FINANCIAL_ESTIMATION_FORM | 5 (5/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| ORIENTATION_CHECKLIST | 5 (2/3) | 0% | 25% | 80% | 0% | KEEP-PANEL |
| CONSENT_AUDIO_VIDEO_RECORDING | 5 (5/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| INFO_ADMISSION_DISCHARGE | 5 (1/4) | 100% | 80% | 100% | 0% | KEEP-PANEL |
| ECG_TRACING | 5 (5/0) | 80% | 80% | 100% | 0% | KEEP-PANEL |
| PRE_POST_ANAESTHESIA_RECORD | 4 (1/3) | 100% | 50% | 100% | 0% | KEEP-PANEL |
| HOSPITAL_SCOPE_OF_SERVICES | 4 (4/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| UNDERSTANDING_HOSPITAL_BILL | 4 (4/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| SURGICAL_SAFETY_TIME_OUT | 4 (4/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| NARCOTIC_PRESCRIPTION | 4 (2/2) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| OPD_RECORD | 4 (4/0) | 0% | 50% | 100% | 0% | KEEP-PANEL |
| ER_INITIAL_ASSESSMENT_DISCHARGE | 4 (4/0) | 50% | 100% | 100% | 0% | KEEP-PANEL |
| BLOOD_SUGAR_MONITORING_CHART | 4 (0/4) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| ECHO_REPORT | 3 (3/0) | 67% | 67% | 100% | 0% | KEEP-PANEL |
| FALL_PREVENTION_EDUCATION | 3 (0/3) | 100% | 33% | 100% | 0% | KEEP-PANEL |
| ACTIVITY_RECORD_BILLING | 3 (0/3) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| ANAESTHESIA_INTRAOP_RECORD | 3 (0/3) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| PREOPERATIVE_INSTRUCTIONS | 3 (0/3) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| IV_INFUSION_THERAPY | 3 (0/3) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| RISK_ASSESSMENT_CAPS | 3 (0/3) | 67% | 100% | 100% | 0% | KEEP-PANEL |
| CONSENT_GI_ENDOSCOPY | 2 (2/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| MRD_DEFICIENCY_CHECKLIST | 2 (2/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| OPERATIVE_NOTE_HANDWRITTEN | 2 (2/0) | 50% | 50% | 50% | 0% | KEEP-PANEL |
| IMPLANT_STICKER_SHEET | 2 (0/2) | 100% | 0% | 0% | 0% | KEEP-PANEL |
| PROGRESS_NOTE | 2 (0/2) | 50% | 50% | 100% | 0% | KEEP-PANEL |
| BLOOD_CENTRE_DOCUMENT | 1 (1/0) | 0% | 0% | 0% | 0% | KEEP-PANEL |
| CONSENT_BLOOD_TRANSFUSION | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| CONSENT_ICU_ADMISSION | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| HOME_MEDICATION_AUTHORIZATION | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| SURGERY_BOOKING_ADDITIONAL_INFO | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| NURSES_PROGRESS_NOTES | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| CONSENT_HIGH_RISK | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| ICU_OBSERVATION_CHART | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| BLOOD_VERIFICATION_FORM | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| ABG_REPORT | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| PULSE_PRESCRIPTION_PRINTOUT | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| DOPPLER_REPORT | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| ULTRASOUND_REPORT | 1 (1/0) | 100% | 100% | 100% | 0% | KEEP-PANEL |
| CONSENT_PREOP_INFORMATION_SHEET | 1 (0/1) | 0% | 0% | 0% | 0% | KEEP-PANEL |
## Promotion table
GLOBAL GATES FAIL on both hospitals (untitled acc|answered 66.3% vs panel 96.2% EHRC, 72.1% vs 89.5% EHBR; EHRC blank recall 5/11 < 6; EHRC drop 6.2 pt vs r7). Every page type: KEEP-PANEL (table above; types with n<5 also lack evidence). No live service changed.
Observations: r8 is better than r7 on EHBR (84.7% vs 78.3%) and blank recall (14/20 vs 5/20, panel 13/20), UNSURE 0%; weaker than r7 on EHRC untitled (66.3% vs 77.2%). Weak types: ER_ASSESSMENT_AND_OBSERVATION, ORIENTATION_CHECKLIST, OPD_RECORD, EMR_PRINTOUT_CONTINUATION, SEPARATOR_OR_NON_RECORD, HANDWRITTEN_NOTE_UNTITLED. Training only covered 83 codes; truth codes outside them cannot be right. UNSURE collapsed to 0% (no calibration; run cycle.calibrate before any retry).
## R2 / files
Adapter: box:tailnet-box/models/medgemma-mrd/8-26b/ (adapter_model.safetensors sha256 in manifest.json; rclone check 0 differences). Dataset: box:tailnet-box/datasets/medgemma-mrd/r8/ (train/val/summary/manifest, images by reference; rclone check 0 differences). Registry models/registry.json entry 26b-r8 (production false). Merged model stays on Modal volume mrd-medgemma-weights ft/26b-r8. Outputs ~/rcr/medgemma/r8eval/out_r8.jsonl, out_r7_ehbr.jsonl, score.md.
