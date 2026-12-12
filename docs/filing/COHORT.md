# Cohort block (`mrd_scan.cohort`, `cohort_index.csv`, `cohort_coverage.json`)
Code: `classifier/run/cohort.py`; wired into the `file` stage (`--cohort-dir DIR`). No model calls, no network, no linking change. Linked documents only (others: `cohort: null`).
Every key is `{value, source}`, nullable. Source order: KX export first, page fields second; Even groupings only from db13 exports (never page text). Keys: specialty, department, treating_doctor, admission_type (surgical|medical|maternity|daycare|emergency), procedures, diagnoses, payer, scheme, admission_date, discharge_date, length_of_stay_days, readmission_30d, membership, programmes, care_manager_followup, surgery_cases.
- Codes (ICD-10-CM / ICD-10-PCS / SNOMED-CT) only when printed in the text with their system; otherwise name only. No name->code lexicon.
- `medical` is claimed only when KX has the admission and nothing surgical/maternity/daycare shows; visits.csv alone gives emergency (ER), daycare (same-day IP) or null.
- Admission diagnoses/procedures pool over documents of one known encounter only; a document with no encounter keeps its own page fields.
- Membership: `is_member_at_admission` needs a membership row covering the admission date; a UHID with no row stays null (absence is not "non-member").
## Export files (db13 read-only exports, `~/rcr/cohort/*_1212.csv`; loaded by filename prefix via `--cohort-dir`)
- `kx_ip_admissions`: joined by (uhid, encounter_id|identifier), else by admission date when unique. Only ~4.4k recent admissions: older scans get cohort keys from visits/page fields only.
- `kx_discharge_summary_records`: (uhid, ipd_no): specialty fallback, discharge date. (`kx_ot_notes` / `kx_discharge_summaries` do not exist in db13.)
- `even_membership`: no start/end dates, only `member_created` and the status NOW. `is_member_at_admission` is False if created after the admission, True if created before and ACTIVE now, else None (undetermined); basis is recorded.
- `surgery_cases`: matched to an admission by `admission__admitted_at` (same day / within stay), else `planned_surgery_date` within the stay; never by created_at. Supplies procedure / diagnosis names (name only) and `surgical`.
- `surgery_recommendations`: prescriptions 0-30 days before the admission with at least one answered field.
- `even_programmes` (dpipe_managed_care_pipeline): `programme_enrolled` = joined, start<=admission<=end; `programme_eligible` = not joined, eligible_date<=admission.
- `care_manager_calls`: TEST* rows skipped. The export holds only undated `post_hospital_followup` rows (no cdmss_care_call rows yet), so a follow-up is tied to an admission only when it is the patient's sole known admission (`matched_by: sole_admission`); otherwise `recorded: null` (`ambiguous_undated`). cdmss calls would count within 30 days after discharge.
A group whose export is absent is `{value: null, source: "not_available"}`. `python -m classifier.run.cohort_report` computes coverage over a whole run dir without staging PDFs.
## Scope of keys
A document with no resolved encounter (none, or pre-KX) gets patient-level keys only (membership, programme eligible/enrolled, as of its document date) and its own page-field diagnoses/procedures; every admission-scoped key (dates, LOS, readmission, KX fields, surgery cases/recommendations, care-manager follow-up) is null, and it forms no admission in the index/coverage. A follow-up is `sole_admission` only when the document has an encounter and the UHID's known admissions (visits, KX admissions, KX discharge records) number one. KX matching ignores rows of another hospital; surgery recommendations must be after the previous stay's discharge.

## Not done
Page-extracted diagnoses/procedures are empty everywhere so far (no read-stage output in these runs). EHBR: no classify/resolve run dir exists yet, so no EHBR coverage.
