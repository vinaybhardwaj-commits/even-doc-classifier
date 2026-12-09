# Catalogue notes

- **Forms:** 134 form codes (plus one NOT_A_FORM_TITLE row; 135 rows). Three codes are untitled page kinds with no title variants (EMR_PRINTOUT_CONTINUATION, HANDWRITTEN_NOTE_UNTITLED, SEPARATOR_OR_NON_RECORD). BLANK_OR_STRUCK_THROUGH, IMPLANT_STICKER_SHEET, ID_DOCUMENT_COPY and OUTSIDE_REPORT also hold printed titles.
- **Coverage:** all 340 titles with >=3 pages (37,152 pages) are placed in exactly one row. That is 98.0% of the 37,925 pages carrying a title and 85.2% of the 43,601 scanned pages. Of those, 401 pages (hospital, vendor and section-heading text) sit in NOT_A_FORM_TITLE. 236 titles of <3 pages (309 pages) matched no rule and are unassigned.
- **Ambiguous merges:**
  - Bare "CONSENT" and "8. CONSENT" went to CONSENT_PROCEDURE_TREATMENT.
  - "AUTHORIZATION BY PATIENT" went to CONSENT_HOSPITALIZATION.
  - NORMAL DISCHARGE went to DISCHARGE_SUMMARY.
  - ECG normal, borderline, abnormal and unconfirmed are one ECG_TRACING.
  - GRBS is merged with the blood sugar chart. Hourly blood sugar stays separate. "GRBS / OXYGEN / VENTILATOR" and equipment usage form one billing log.
  - CAPS and APS risk tools are kept apart; the truncated "PS" title went to APS.
  - "PROCEDURE RECORD" went to ACTIVITY_RECORD_BILLING.
  - Scoring calculation went to APACHE II.
  - Part C sections (patient details, treating-doctor part) merged into the cashless request.
  - Pre-anaesthesia check-up, post-anaesthesia record, the combined pre/post sheet and the intra-operative anaesthesia record are four separate forms.
  - Blood transfusion report merged into transfusion monitoring.
  - External lab and clinic letterheads went to OUTSIDE_REPORT.
- **Excluded for identifiers or personal names:** 6 titles (6 pages).
- Titles with <3 pages were assigned only where an existing rule matched.

## Rulings
- 9 Dec 2026, Dr Vinay Bhardwaj: advice on discharge is part of every discharge summary; a summary without advice is incomplete, and advice on its own is not a document. ADVICE_ON_DISCHARGE is merged into DISCHARGE_SUMMARY. "Leave against medical advice" titles moved to DISCHARGE_AGAINST_MEDICAL_ADVICE (DAMA/LAMA).
