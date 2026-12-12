# Cohort block (`mrd_scan.cohort`, `cohort_index.csv`, `cohort_coverage.json`)
Code: `classifier/run/cohort.py`; wired into the `file` stage (`--cohort-dir DIR`). No model calls, no network, no linking change. Linked documents only (others: `cohort: null`).
Every key is `{value, source}`, nullable. Source order: KX export first, page fields second; Even groupings only from db13 exports (never page text). Keys: specialty, department, treating_doctor, admission_type (surgical|medical|maternity|daycare|emergency), procedures, diagnoses, payer, scheme, admission_date, discharge_date, length_of_stay_days, readmission_30d, membership, programmes, care_manager_followup, surgery_cases.
- Codes (ICD-10-CM / ICD-10-PCS / SNOMED-CT) only when printed in the text with their system; otherwise name only. No name->code lexicon.
- `medical` is claimed only when KX has the admission and nothing surgical/maternity/daycare shows; visits.csv alone gives emergency (ER), daycare (same-day IP) or null.
- Admission diagnoses/procedures pool over documents of one known encounter only; a document with no encounter keeps its own page fields.
- Membership: `is_member_at_admission` needs a membership row covering the admission date; a UHID with no row stays null (absence is not "non-member").
## Export files (UNVERIFIED columns for db13; KX columns follow the Nov-26 snapshot)
kx_ip_admissions*, kx_discharge_summar*, kx_ot_notes*, even_membership*, even_programmes*, care_manager_calls*, surgery_cases* (CSV/JSON/JSONL). A missing file = null keys, listed in `cohort_coverage.json.unavailable_exports`.
## Not found / not done
db13 was not reachable from this session (no credentials/dbsense pattern found), so the Even tables (accounts, members, plans, programme/pathway enrolment, care-manager calls, surgery_cases, prescription_surgery_recommendation) were not located or queried; their column names above are assumptions to confirm.
