# Form catalogue v1.4 changelog

Built by `classifier/catalogue_v14.py` from catalogue v1.3.1 (`taxonomy/form_catalogue.csv`, unchanged) and `taxonomy/ehbr_title_decisions_v1.4.csv`. Every addition is scoped to hospital **EHBR** (Altius, HBR Layout): it sits in the new `hospital_title_variants` column and decides a page only when `load_title_map(..., hospital="EHBR")` is used.

Decisions: Opus looked at 2-4 sample pages per EHBR title with >= 3 pages; Gemini 3.5 Flash (Vertex, thinking 0) decided blind from the title, 2 sample pages and the catalogue. Titles both agreed on are in v1.4; the titles they disagreed on were settled by a **Fable tiebreak** (Fable 5.1) and are marked so below.

## New forms (11, hospital EHBR)

| form_code | name | family | pulse_class |
| --- | --- | --- | --- |
| NURSING_INITIAL_ASSESSMENT | Initial nursing assessment on admission | ASSESSMENT | PATIENT_CHART |
| DISCHARGE_TRACKING_SHEET | Discharge tracking sheet (discharge process timings) | DISCHARGE | PATIENT_CHART |
| POST_OPERATIVE_ORDERS | Post-operative orders (printed order set) | ORDERS_AND_MEDICATION | PATIENT_CHART |
| PRE_OPERATIVE_ORDERS | Pre-operative orders (printed order set) | ORDERS_AND_MEDICATION | PATIENT_CHART |
| DOCTOR_CARE_PLAN | Care plan (initial doctor's orders; medication orders go in the drug card) | CLINICAL_NOTES | PATIENT_CHART |
| DOCTOR_INITIAL_ASSESSMENT | Doctor's initial assessment form (inpatient) | ASSESSMENT | PATIENT_CHART |
| ANAESTHESIA_CARE_PATHWAY_COVER | Anaesthesia surgical care pathway (booklet cover) | SURGERY_AND_ANAESTHESIA | PATIENT_CHART |
| INSURANCE_CLAIM_VERIFICATION_LETTER | Insurance TPA request to verify / obtain copies of medical records | BILLING_AND_INSURANCE | PATIENT_CHART |
| CONSENT_FORMULA_FEED | Consent for giving formula feed (newborn) | CONSENT | CONSENT_FORM |
| NEWBORN_POSTNATAL_ROUNDS_SHEET | Post natal rounds sheet (newborn day 1-3 rounds) | CLINICAL_NOTES | PATIENT_CHART |
| NEWBORN_DISCHARGE_CHECKLIST | Newborn discharge check list | DISCHARGE | PATIENT_CHART |

## Added title variants (76, hospital EHBR)

| hospital | title | pages in EHBR sample | decision | form_code | decided by |
| --- | --- | --- | --- | --- | --- |
| EHBR | INVESTIGATIONS / PROCEDURES | 33 | map_to | ACTIVITY_RECORD_BILLING | Opus + Gemini agreed |
| EHBR | PHYSIOTHERAPY | 25 | map_to | ACTIVITY_RECORD_BILLING | Fable tiebreak |
| EHBR | LABORATORY / BLOOD BANK SERVICES | 23 | map_to | ACTIVITY_RECORD_BILLING | Opus + Gemini agreed |
| EHBR | NURSE CHART | 13 | map_to | ACTIVITY_RECORD_BILLING | Opus + Gemini agreed |
| EHBR | RADIOLOGY / SCANS | 8 | map_to | ACTIVITY_RECORD_BILLING | Opus + Gemini agreed |
| EHBR | LABORATORY / BLOOD BANK SERVICES / NURSE CHART | 7 | map_to | ACTIVITY_RECORD_BILLING | Opus + Gemini agreed |
| EHBR | PHYSIOTHERAPY / OPERATION / PROCEDURE CHART | 4 | map_to | ACTIVITY_RECORD_BILLING | Opus + Gemini agreed |
| EHBR | ADMISSION REQUEST | 15 | map_to | ADMISSION_SLIP | Opus + Gemini agreed |
| EHBR | ANAESTHESIA SURGICAL CARE PATHWAY | 10 | new_form | ANAESTHESIA_CARE_PATHWAY_COVER | Opus + Gemini agreed |
| EHBR | ANAESTHESIA CHART | 19 | map_to | ANAESTHESIA_INTRAOP_RECORD | Opus + Gemini agreed |
| EHBR | REGIONAL ANAESTHESIA | 7 | map_to | ANAESTHESIA_INTRAOP_RECORD | Opus + Gemini agreed |
| EHBR | ISSUE REPORT | 5 | map_to | BLOOD_COMPATIBILITY_ISSUE_REPORT | Opus + Gemini agreed |
| EHBR | DIABETIC CHART | 19 | map_to | BLOOD_SUGAR_MONITORING_CHART | Opus + Gemini agreed |
| EHBR | CONSENT FOR ANESTHESIA | 11 | map_to | CONSENT_ANAESTHESIA | Opus + Gemini agreed |
| EHBR | CONSENT FOR BLOOD AND BLOOD COMPONENT TRANSFUSION | 7 | map_to | CONSENT_BLOOD_TRANSFUSION | Opus + Gemini agreed |
| EHBR | CONSENT FOR GIVING FORMULA FEED | 3 | new_form | CONSENT_FORMULA_FEED | Opus + Gemini agreed |
| EHBR | CONSENT FOR ADMISSION | 51 | map_to | CONSENT_HOSPITALIZATION | Opus + Gemini agreed |
| EHBR | CONSENT FOR TREATMENT | 25 | map_to | CONSENT_PROCEDURE_TREATMENT | Opus + Gemini agreed |
| EHBR | CONSENT FOR SURGERY | 23 | map_to | CONSENT_PROCEDURE_TREATMENT | Opus + Gemini agreed |
| EHBR | INFORMED CONSENT FOR SURGERY | 6 | map_to | CONSENT_PROCEDURE_TREATMENT | Opus + Gemini agreed |
| EHBR | BILLING CLEARANCE BY DEPARTMENT HEADS / IN-CAHRGE AT THE TIME DISCHARGES | 29 | map_to | DISCHARGE_CLEARANCE_SLIP | Opus + Gemini agreed |
| EHBR | DISCHARGE CLEARANCE | 14 | map_to | DISCHARGE_CLEARANCE_SLIP | Opus + Gemini agreed |
| EHBR | ANY OTHER INFORMATION \ MISCELLANEOUS | 4 | map_to | DISCHARGE_CLEARANCE_SLIP | Opus + Gemini agreed |
| EHBR | NEWBORN DISCHARGE SUMMARY | 5 | map_to | DISCHARGE_SUMMARY | Opus + Gemini agreed |
| EHBR | DISCHARGE TRACKING SHEET | 30 | new_form | DISCHARGE_TRACKING_SHEET | Opus + Gemini agreed |
| EHBR | CARE PLAN (MEDICATION ORDERS TO BE WRITTEN IN THE DRUG CARD) | 14 | new_form | DOCTOR_CARE_PLAN | Opus + Gemini agreed |
| EHBR | INITIAL ASSESSMENT FORM | 14 | new_form | DOCTOR_INITIAL_ASSESSMENT | Opus + Gemini agreed |
| EHBR | SYSTEMIC EXAMINATION (CVS/RS/CNS/ABDOMEN)/ LOCAL EXAMINATION IF APPLICABLE ! | 6 | map_to | DOCTOR_INITIAL_ASSESSMENT | Fable tiebreak |
| EHBR | 2D ECHOCARDIOGRAPHY & COLOUR DOPPLER REPORT | 6 | map_to | ECHO_REPORT | Opus + Gemini agreed |
| EHBR | SURGERY / PROCEDURE CHART | 32 | map_to | EQUIPMENT_USAGE_LOG | Fable tiebreak |
| EHBR | ED SUMMARY | 3 | map_to | ER_INITIAL_ASSESSMENT_DISCHARGE | Opus + Gemini agreed |
| EHBR | IN-PATIENT RECORD | 58 | map_to | FACESHEET | Opus + Gemini agreed |
| EHBR | ADMISSION CHECKLIST | 4 | map_to | INPATIENT_CHECKLIST | Opus + Gemini agreed |
| EHBR | AUTHORIZATION LETTER | 3 | map_to | INSURANCE_CLAIM_VERIFICATION_LETTER | Fable tiebreak |
| EHBR | REQUEST TO VERIFY / OBTAIN COPIES OF THE MEDICAL RECORDS | 3 | new_form | INSURANCE_CLAIM_VERIFICATION_LETTER | Opus + Gemini agreed |
| EHBR | INTAKE AND OUTPUT CHART | 128 | map_to | INTAKE_OUTPUT_CHART | Opus + Gemini agreed |
| EHBR | INPATIENT BILL | 9 | map_to | INVOICE_OR_BILL | Opus + Gemini agreed |
| EHBR | GST/TAX INVOICE | 3 | map_to | INVOICE_OR_BILL | Opus + Gemini agreed |
| EHBR | FLUID CHART | 4 | map_to | IV_INFUSION_THERAPY | Opus + Gemini agreed |
| EHBR | LABORATORY INVESTIGATION REPORT | 165 | map_to | LAB_REPORT_GENERIC | Opus + Gemini agreed |
| EHBR | LABORATORY REPORTS | 8 | map_to | LAB_REPORT_GENERIC | Opus + Gemini agreed |
| EHBR | DISCHARGE CHECK LIST | 3 | new_form | NEWBORN_DISCHARGE_CHECKLIST | Opus + Gemini agreed |
| EHBR | POST NATAL ROUNDS SHEET | 3 | new_form | NEWBORN_POSTNATAL_ROUNDS_SHEET | Opus + Gemini agreed |
| EHBR | ANAESTHESIA RECORD | 27 | not_a_title | NOT_A_FORM_TITLE | Fable tiebreak |
| EHBR | FINAL REPORT | 3 | not_a_title | NOT_A_FORM_TITLE | Opus + Gemini agreed |
| EHBR | NURSES PROGRESS CHART | 336 | map_to | NURSES_PROGRESS_NOTES | Opus + Gemini agreed |
| EHBR | NURSING NOTES | 134 | map_to | NURSES_PROGRESS_NOTES | Opus + Gemini agreed |
| EHBR | INITIAL ASSESSMENT NURSING | 42 | new_form | NURSING_INITIAL_ASSESSMENT | Opus + Gemini agreed |
| EHBR | VULNERABLE PATIENT | 11 | map_to | NURSING_INITIAL_ASSESSMENT | Fable tiebreak |
| EHBR | OPERATION RECORD | 34 | map_to | OPERATIVE_NOTE_HANDWRITTEN | Opus + Gemini agreed |
| EHBR | OPERATIVE NOTES | 8 | map_to | OPERATIVE_NOTE_HANDWRITTEN | Opus + Gemini agreed |
| EHBR | PROCEDURE NOTES: | 8 | map_to | OPERATIVE_NOTE_HANDWRITTEN | Opus + Gemini agreed |
| EHBR | TEST REPORT | 17 | map_to | OUTSIDE_REPORT | Opus + Gemini agreed |
| EHBR | CENTRAL LABORATORY REPORT | 9 | map_to | OUTSIDE_REPORT | Fable tiebreak |
| EHBR | PHARMEASY LABS | 7 | map_to | OUTSIDE_REPORT | Opus + Gemini agreed |
| EHBR | CLINICAL LABORATORY REPORT | 3 | map_to | OUTSIDE_REPORT | Fable tiebreak |
| EHBR | PERIPHERAL IV MONITORING CHECKLIST | 8 | map_to | PHLEBITIS_MONITORING_CHART | Opus + Gemini agreed |
| EHBR | V.I.P. SCORE (VISUAL INFUSION PHLEBITIS SCORE) | 3 | map_to | PHLEBITIS_MONITORING_CHART | Opus + Gemini agreed |
| EHBR | POST-SEDATION RECOVERY SCORE SHEET | 10 | map_to | POST_ANAESTHESIA_RECORD | Opus + Gemini agreed |
| EHBR | IMMEDIATE POST OPERATIVE PERIOD | 9 | map_to | POST_ANAESTHESIA_RECORD | Fable tiebreak |
| EHBR | IN PACU | 9 | map_to | POST_ANAESTHESIA_RECORD | Opus + Gemini agreed |
| EHBR | POST OPERATIVE ORDERS | 27 | new_form | POST_OPERATIVE_ORDERS | Opus + Gemini agreed |
| EHBR | PRE ANAESTHETIC RECORD | 9 | map_to | PRE_ANAESTHESIA_CHECKUP | Opus + Gemini agreed |
| EHBR | ANAESTHESIA SAFETY CHECK LIST | 9 | map_to | PRE_ANAESTHESIA_CHECKUP | Fable tiebreak |
| EHBR | PRE - ANAE STHETIC RE CORD | 8 | map_to | PRE_ANAESTHESIA_CHECKUP | Opus + Gemini agreed |
| EHBR | PRE OPERATIVE ORDERS | 21 | new_form | PRE_OPERATIVE_ORDERS | Opus + Gemini agreed |
| EHBR | DOCTOR'S ORDERS | 314 | map_to | PROGRESS_NOTE | Fable tiebreak |
| EHBR | DOCTORS PROGRESS CHART | 55 | map_to | PROGRESS_NOTE | Opus + Gemini agreed |
| EHBR | DEPARTMENT OF RADIOLOGY AND IMAGING | 6 | map_to | RADIOLOGY_DEPARTMENT_REPORT | Opus + Gemini agreed |
| EHBR | DOCTORS MEDICATION ORDERS AND NURSES ADMINISTRATION RECORD | 87 | map_to | REGULAR_DRUG_PRESCRIPTIONS | Opus + Gemini agreed |
| EHBR | SURGICAL SAFETY CHECKLIST | 19 | map_to | SURGICAL_SAFETY_TIME_OUT | Opus + Gemini agreed |
| EHBR | SAFE SURGERY CHECK LIST | 10 | map_to | SURGICAL_SAFETY_TIME_OUT | Opus + Gemini agreed |
| EHBR | IN PATIENT RECORD GRAPHIC (T.P.R.) CHART | 45 | map_to | VITALS_CHART | Opus + Gemini agreed |
| EHBR | HAEMODYNAMIC / HOURLY VITALS MONITORING | 19 | map_to | VITALS_CHART | Opus + Gemini agreed |
| EHBR | NURSES' DAILY RECORD | 28 | map_to | WARD_DRUG_CHART | Opus + Gemini agreed |
| EHBR | DRUG PRESCRIPTION CHART | 10 | map_to | WARD_DRUG_CHART | Fable tiebreak |

## Fable tiebreak (12 titles where Opus and Gemini disagreed)

| hospital | title | pages | Opus | Gemini | Fable tiebreak (in v1.4) |
| --- | --- | --- | --- | --- | --- |
| EHBR | DOCTOR'S ORDERS | 314 | map_to PROGRESS_NOTE | new_form DOCTORS_ORDERS | map_to PROGRESS_NOTE |
| EHBR | SURGERY / PROCEDURE CHART | 32 | map_to ACTIVITY_RECORD_BILLING | map_to EQUIPMENT_USAGE_LOG | map_to EQUIPMENT_USAGE_LOG |
| EHBR | ANAESTHESIA RECORD | 27 | not_a_title  | map_to PRE_POST_ANAESTHESIA_RECORD | not_a_title  |
| EHBR | PHYSIOTHERAPY | 25 | map_to ACTIVITY_RECORD_BILLING | new_form PHYSIOTHERAPY_AND_OPERATION_RECORD | map_to ACTIVITY_RECORD_BILLING |
| EHBR | VULNERABLE PATIENT | 11 | new_form NURSING_INITIAL_ASSESSMENT | new_form VULNERABLE_PATIENT_ASSESSMENT | map_to NURSING_INITIAL_ASSESSMENT |
| EHBR | DRUG PRESCRIPTION CHART | 10 | map_to REGULAR_DRUG_PRESCRIPTIONS | map_to WARD_DRUG_CHART | map_to WARD_DRUG_CHART |
| EHBR | ANAESTHESIA SAFETY CHECK LIST | 9 | map_to PRE_ANAESTHESIA_CHECKUP | map_to PRE_POST_ANAESTHESIA_RECORD | map_to PRE_ANAESTHESIA_CHECKUP |
| EHBR | IMMEDIATE POST OPERATIVE PERIOD | 9 | map_to POST_ANAESTHESIA_RECORD | map_to PRE_POST_ANAESTHESIA_RECORD | map_to POST_ANAESTHESIA_RECORD |
| EHBR | CENTRAL LABORATORY REPORT | 9 | map_to OUTSIDE_REPORT | map_to LAB_REPORT_GENERIC | map_to OUTSIDE_REPORT |
| EHBR | SYSTEMIC EXAMINATION (CVS/RS/CNS/ABDOMEN)/ LOCAL EXAMINATION IF APPLICABLE ! | 6 | new_form DOCTOR_INITIAL_ASSESSMENT | not_a_title  | map_to DOCTOR_INITIAL_ASSESSMENT |
| EHBR | AUTHORIZATION LETTER | 3 | new_form INSURANCE_CLAIM_VERIFICATION_LETTER | map_to INSURANCE_POLICY_DOCUMENT | map_to INSURANCE_CLAIM_VERIFICATION_LETTER |
| EHBR | CLINICAL LABORATORY REPORT | 3 | map_to OUTSIDE_REPORT | map_to LAB_REPORT_GENERIC | map_to OUTSIDE_REPORT |
