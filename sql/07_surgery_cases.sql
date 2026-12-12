-- UNVERIFIED names. -> ~/rcr/cohort/surgery_cases.csv. Wanted: kx_uhid, encounter_id (if present), case_id, procedure, status, recommendation, appropriateness, surgery_date / created_at.
-- Brief names surgery_cases and prescription_surgery_recommendation; join keys unknown. Adjust after 00_discover.
SELECT i.kx_uhid, c.uid AS case_id, c.procedure_name AS procedure, c.status, c.created_at, c.surgery_date,
       r.recommendation, r.appropriateness
FROM individuals i
JOIN surgery_cases c ON c.individual_uid = i.uid                       -- GUESS
LEFT JOIN prescription_surgery_recommendation r ON r.surgery_case_uid = c.uid   -- GUESS
WHERE i.kx_uhid IS NOT NULL
LIMIT 500000;
