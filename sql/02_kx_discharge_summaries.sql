-- -> ~/rcr/cohort/kx_discharge_summaries.csv   (table may be kx_discharge_summary_records in db13: use whichever exists)
WITH hosp(hospital_uid) AS (VALUES ('vZmEPseTKP3vS3DrZzrv'))
SELECT d.uhid, d.ipd_no, d.admission_date_time, d.discharge_date_time, d.discharge_type,
       d.admitting_doctor_speciality, d.treating_doctor_speciality, d.treating_doctor_team, d.status
FROM kx_discharge_summaries d JOIN hosp h ON h.hospital_uid = d.hospital_uid
WHERE d.uhid IS NOT NULL
ORDER BY d.uhid, d.admission_date_time
LIMIT 500000;
