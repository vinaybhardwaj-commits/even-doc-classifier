## Calibration (target 97% answered accuracy; truth = verified labels of the calib split, n=3318 pages)
Honest check (fit on half the files, test on the other half, n=1702): before 92.7% acc|ans at 100.0% coverage -> after 97.9% at 84.2% coverage.

| group | n | threshold | coverage | acc\|ans | reached |
|---|---|---|---|---|---|
| U | 483 | 0.9982 | 59% | 97.2% | True |
| DISCHARGE_SUMMARY | 460 | 0.8321 | 100% | 98.3% | True |
| ECHO_REPORT | 159 | 0.9391 | 100% | 100.0% | True |
| IV_INFUSION_THERAPY | 127 | 0.9925 | 65% | 97.6% | True |
| DISCHARGE_CLEARANCE_SLIP | 127 | 0.9973 | 100% | 100.0% | True |
| DISCHARGE_HANDOVER_FORM | 124 | 0.9999 | 100% | 100.0% | True |
| CONSENT_ANAESTHESIA | 123 | 0.9938 | 100% | 100.0% | True |
| SURGERY_CLEARANCE_SLIP | 118 | 0.9992 | 100% | 100.0% | True |
| ADMISSION_SLIP | 103 | 0.7740 | 100% | 99.0% | True |
| FINANCIAL_ESTIMATION_FORM | 99 | 0.9809 | 100% | 99.0% | True |
| FACESHEET | 94 | 0.5208 | 100% | 100.0% | True |
| MRD_DEFICIENCY_CHECKLIST | 94 | 0.9999 | 95% | 97.8% | True |
| CONSENT_HOSPITALIZATION | 90 | 1.0100 | 0% | - | False |
| REGULAR_DRUG_PRESCRIPTIONS | 83 | 0.6861 | 90% | 97.3% | True |
| CONSENT_PROCEDURE_TREATMENT | 81 | 0.5294 | 100% | 100.0% | True |
| PROGRESS_NOTE | 79 | 0.9948 | 71% | 98.2% | True |
| WARD_DRUG_CHART | 76 | 0.7867 | 93% | 97.2% | True |
| INTAKE_OUTPUT_CHART | 66 | 0.9997 | 100% | 100.0% | True |
| BLOOD_SUGAR_MONITORING_CHART | 65 | 0.4550 | 100% | 98.5% | True |
| PRE_POST_ANAESTHESIA_RECORD | 58 | 0.9989 | 21% | 100.0% | True |
| ANAESTHESIA_INTRAOP_RECORD | 54 | 0.9346 | 100% | 100.0% | True |
| ECG_TRACING | 53 | 0.9786 | 100% | 98.1% | True |
| FALL_PREVENTION_EDUCATION | 53 | 1.0000 | 100% | 100.0% | True |
| LAB_HEMATOLOGY | 52 | 0.9999 | 17% | 100.0% | True |
| ER_ASSESSMENT_AND_OBSERVATION | 51 | 0.7456 | 94% | 97.9% | True |
| LAB_BIOCHEMISTRY | 47 | 0.9999 | 23% | 100.0% | True |
| ULTRASOUND_REPORT | 38 | 0.9632 | 87% | 97.0% | False |
| CONSENT_BLOOD_TRANSFUSION | 36 | 0.9998 | 100% | 100.0% | True |
| NARCOTIC_PRESCRIPTION | 35 | 0.9995 | 100% | 100.0% | True |
| LAB_SEROLOGY | 35 | 0.9997 | 49% | 100.0% | True |
| CONSENT_ICU_ADMISSION | 29 | 0.9997 | 97% | 100.0% | True |
| VITALS_CHART | 26 | 0.8219 | 100% | 100.0% | True |
| HOSPITAL_SCOPE_OF_SERVICES | 25 | 1.0000 | 100% | 100.0% | True |
| UNDERSTANDING_HOSPITAL_BILL | 25 | 1.0000 | 100% | 100.0% | True |
| SURGICAL_SAFETY_TIME_OUT | 25 | 1.0000 | 100% | 100.0% | True |
| NURSES_PROGRESS_NOTES | 25 | 0.7773 | 28% | 100.0% | True |

## Slices on the blind keys (acc|answered / UNSURE / blank recall)
| slice | n | r9 raw | r9 calibrated | r8 | r7 | pipeline |
|---|---|---|---|---|---|---|
| EHRC all | 200 | 82.5% / 0.0% / 5/11 | 89.4% / 24.5% / 5/11 | 78.5% / 0.0% / 5/11 | 84.7% / 2.0% / 0/11 | 95.0% / 0.0% / 6/11 |
| EHRC titled | 96 | 91.7% / 0.0% / 0/4 | 95.0% / 16.7% / 0/4 | 91.7% / 0.0% / 0/4 | 92.6% / 1.0% / 0/4 | 93.8% / 0.0% / 0/4 |
| EHRC untitled | 104 | 74.0% / 0.0% / 5/7 | 83.1% / 31.7% / 5/7 | 66.3% / 0.0% / 5/7 | 77.2% / 2.9% / 0/7 | 96.2% / 0.0% / 6/7 |
| EHBR all | 196 | 90.3% / 0.0% / 9/9 | 94.9% / 30.6% / 9/9 | 84.7% / 0.0% / 9/9 | 78.3% / 10.7% / 5/9 | 93.9% / 0.0% / 7/9 |
| EHBR titled | 110 | 97.3% / 0.0% / 1/1 | 100.0% / 19.1% / 1/1 | 94.5% / 0.0% / 1/1 | 83.0% / 3.6% / 0/1 | 97.3% / 0.0% / 0/1 |
| EHBR untitled | 86 | 81.4% / 0.0% / 8/8 | 85.1% / 45.3% / 8/8 | 72.1% / 0.0% / 8/8 | 71.0% / 19.8% / 5/8 | 89.5% / 0.0% / 7/8 |
| both all | 396 | 86.4% / 0.0% / 14/20 | 92.0% / 27.5% / 14/20 | 81.6% / 0.0% / 14/20 | 81.7% / 6.3% / 5/20 | 94.4% / 0.0% / 13/20 |
| both titled | 206 | 94.7% / 0.0% / 1/5 | 97.6% / 18.0% / 1/5 | 93.2% / 0.0% / 1/5 | 87.6% / 2.4% / 0/5 | 95.6% / 0.0% / 0/5 |
| both untitled | 190 | 77.4% / 0.0% / 13/15 | 83.9% / 37.9% / 13/15 | 68.9% / 0.0% / 13/15 | 74.7% / 10.5% / 5/15 | 93.2% / 0.0% / 13/15 |

Global gate (r9 calibrated): FAIL - EHRC all acc|ans 89.4% < pipeline 95.0% - 2pt; EHRC all UNSURE 24.5% > 15%; EHRC blank recall 5/11 < pipeline 6; EHRC titled UNSURE 16.7% > 15%; EHRC untitled acc|ans 83.1% < pipeline 96.2% - 2pt; EHRC untitled acc|ans 83.1% < 91%; EHRC untitled UNSURE 31.7% > 15%; EHBR all UNSURE 30.6% > 15%; EHBR titled UNSURE 19.1% > 15%; EHBR untitled acc|ans 85.1% < pipeline 89.5% - 2pt; EHBR untitled acc|ans 85.1% < 91%; EHBR untitled UNSURE 45.3% > 15%; both all acc|ans 92.0% < pipeline 94.4% - 2pt; both all UNSURE 27.5% > 15%; both titled UNSURE 18.0% > 15%; both untitled acc|ans 83.9% < pipeline 93.2% - 2pt; both untitled acc|ans 83.9% < 91%; both untitled UNSURE 37.9% > 15%

## Coverage vs accuracy (global confidence cut on the raw r9 answers; both keys)
| min conf | coverage | acc\|ans | answered |
|---|---|---|---|
| **both** | | | |
| 0.0 | 100.0% | 86.4% | 396 |
| 0.5 | 96.2% | 88.7% | 381 |
| 0.7 | 92.7% | 90.2% | 367 |
| 0.8 | 90.7% | 90.5% | 359 |
| 0.9 | 84.6% | 91.6% | 335 |
| 0.95 | 79.0% | 93.6% | 313 |
| 0.98 | 77.3% | 93.5% | 306 |
| 0.99 | 74.5% | 94.6% | 295 |
| 0.995 | 72.2% | 95.1% | 286 |
| **untitled** | | | |
| 0.0 | 100.0% | 77.4% | 190 |
| 0.5 | 93.7% | 80.9% | 178 |
| 0.7 | 87.9% | 83.2% | 167 |
| 0.8 | 84.7% | 83.2% | 161 |
| 0.9 | 74.2% | 85.1% | 141 |
| 0.95 | 64.7% | 87.8% | 123 |
| 0.98 | 62.6% | 87.4% | 119 |
| 0.99 | 57.4% | 89.9% | 109 |
| 0.995 | 55.8% | 89.6% | 106 |

## Per page type (pooled over both keys; truth code)
| page type | n (EHRC/EHBR) | r9cal acc\|ans | r9cal UNSURE | r8 | r7 | pipeline | verdict |
|---|---|---|---|---|---|---|---|
| CONSENT_PROCEDURE_TREATMENT | 38 (19/19) | 97% | 13% | 76% | 88% | 100% | KEEP-PANEL |
| CONSENT_HOSPITALIZATION | 34 (10/24) | 0% | 100% | 74% | 83% | 100% | KEEP-PANEL |
| DISCHARGE_SUMMARY | 23 (23/0) | 100% | 9% | 74% | 73% | 96% | KEEP-PANEL |
| ID_DOCUMENT_COPY | 23 (8/15) | 100% | 4% | 100% | 95% | 100% | KEEP-PANEL |
| BLANK_OR_STRUCK_THROUGH | 20 (11/9) | 55% | 45% | 70% | 26% | 65% | KEEP-PANEL |
| INVESTIGATION_LOG | 16 (0/16) | 100% | 44% | 100% | 80% | 100% | KEEP-PANEL |
| CONSENT_ANAESTHESIA | 13 (5/8) | 100% | 0% | 100% | 92% | 100% | KEEP-PANEL |
| INTAKE_OUTPUT_CHART | 13 (0/13) | 100% | 8% | 92% | 85% | 100% | KEEP-PANEL |
| DISCHARGE_HANDOVER_FORM | 11 (5/6) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| HANDWRITTEN_NOTE_UNTITLED | 10 (4/6) | 0% | 60% | 50% | 88% | 90% | KEEP-PANEL |
| REGULAR_DRUG_PRESCRIPTIONS | 9 (6/3) | 100% | 33% | 100% | 100% | 100% | KEEP-PANEL |
| FACESHEET | 9 (4/5) | 100% | 0% | 100% | 89% | 100% | KEEP-PANEL |
| PATIENT_RIGHTS_RESPONSIBILITIES | 9 (5/4) | 100% | 11% | 100% | 100% | 100% | KEEP-PANEL |
| SEPARATOR_OR_NON_RECORD | 9 (8/1) | 0% | 89% | 44% | 100% | 89% | KEEP-PANEL |
| ER_ASSESSMENT_AND_OBSERVATION | 9 (4/5) | 100% | 0% | 33% | 29% | 78% | KEEP-PANEL |
| DISCHARGE_CLEARANCE_SLIP | 8 (5/3) | 100% | 0% | 100% | 88% | 100% | KEEP-PANEL |
| WARD_DRUG_CHART | 8 (4/4) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| CONSENT_HIV_TESTING | 7 (2/5) | 100% | 29% | 86% | 100% | 100% | KEEP-PANEL |
| SURGERY_CLEARANCE_SLIP | 7 (3/4) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| ADMISSION_SLIP | 6 (6/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| ROOM_READINESS_CHECKLIST | 6 (3/3) | 100% | 33% | 83% | 60% | 100% | KEEP-PANEL |
| EMR_PRINTOUT_CONTINUATION | 6 (2/4) | 0% | 33% | 0% | 20% | 33% | KEEP-PANEL |
| FINANCIAL_ESTIMATION_FORM | 5 (5/0) | 100% | 40% | 100% | 100% | 100% | KEEP-PANEL |
| ORIENTATION_CHECKLIST | 5 (2/3) | 0% | 100% | 0% | 25% | 80% | KEEP-PANEL |
| CONSENT_AUDIO_VIDEO_RECORDING | 5 (5/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| INFO_ADMISSION_DISCHARGE | 5 (1/4) | 100% | 0% | 100% | 80% | 100% | KEEP-PANEL |
| ECG_TRACING | 5 (5/0) | 100% | 0% | 80% | 80% | 100% | KEEP-PANEL |
| PRE_POST_ANAESTHESIA_RECORD | 4 (1/3) | 100% | 75% | 100% | 50% | 100% | KEEP-PANEL |
| HOSPITAL_SCOPE_OF_SERVICES | 4 (4/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| UNDERSTANDING_HOSPITAL_BILL | 4 (4/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| SURGICAL_SAFETY_TIME_OUT | 4 (4/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| NARCOTIC_PRESCRIPTION | 4 (2/2) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| OPD_RECORD | 4 (4/0) | 0% | 75% | 0% | 50% | 100% | KEEP-PANEL |
| ER_INITIAL_ASSESSMENT_DISCHARGE | 4 (4/0) | 0% | 25% | 50% | 100% | 100% | KEEP-PANEL |
| BLOOD_SUGAR_MONITORING_CHART | 4 (0/4) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| ECHO_REPORT | 3 (3/0) | 100% | 33% | 67% | 67% | 100% | KEEP-PANEL |
| FALL_PREVENTION_EDUCATION | 3 (0/3) | 100% | 0% | 100% | 33% | 100% | KEEP-PANEL |
| ACTIVITY_RECORD_BILLING | 3 (0/3) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| ANAESTHESIA_INTRAOP_RECORD | 3 (0/3) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| PREOPERATIVE_INSTRUCTIONS | 3 (0/3) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| IV_INFUSION_THERAPY | 3 (0/3) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| RISK_ASSESSMENT_CAPS | 3 (0/3) | 0% | 100% | 67% | 100% | 100% | KEEP-PANEL |
| CONSENT_GI_ENDOSCOPY | 2 (2/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| MRD_DEFICIENCY_CHECKLIST | 2 (2/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| OPERATIVE_NOTE_HANDWRITTEN | 2 (2/0) | 0% | 0% | 50% | 50% | 50% | KEEP-PANEL |
| IMPLANT_STICKER_SHEET | 2 (0/2) | 0% | 100% | 100% | 0% | 0% | KEEP-PANEL |
| PROGRESS_NOTE | 2 (0/2) | 100% | 50% | 50% | 50% | 100% | KEEP-PANEL |
| BLOOD_CENTRE_DOCUMENT | 1 (1/0) | 0% | 0% | 0% | 0% | 0% | KEEP-PANEL |
| CONSENT_BLOOD_TRANSFUSION | 1 (1/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| CONSENT_ICU_ADMISSION | 1 (1/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| HOME_MEDICATION_AUTHORIZATION | 1 (1/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| SURGERY_BOOKING_ADDITIONAL_INFO | 1 (1/0) | 0% | 100% | 100% | 100% | 100% | KEEP-PANEL |
| NURSES_PROGRESS_NOTES | 1 (1/0) | 0% | 100% | 100% | 100% | 100% | KEEP-PANEL |
| CONSENT_HIGH_RISK | 1 (1/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| ICU_OBSERVATION_CHART | 1 (1/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| BLOOD_VERIFICATION_FORM | 1 (1/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| ABG_REPORT | 1 (1/0) | 0% | 100% | 100% | 100% | 100% | KEEP-PANEL |
| PULSE_PRESCRIPTION_PRINTOUT | 1 (1/0) | 0% | 100% | 100% | 100% | 100% | KEEP-PANEL |
| DOPPLER_REPORT | 1 (1/0) | 0% | 100% | 100% | 100% | 100% | KEEP-PANEL |
| ULTRASOUND_REPORT | 1 (1/0) | 100% | 0% | 100% | 100% | 100% | KEEP-PANEL |
| CONSENT_PREOP_INFORMATION_SHEET | 1 (0/1) | 0% | 0% | 0% | 0% | 0% | KEEP-PANEL |

## Unlabelled ehbr2 sample (n=2000, no labels, measured only): UNSURE after calibration 48.8%; raw UNSURE 0.0%
