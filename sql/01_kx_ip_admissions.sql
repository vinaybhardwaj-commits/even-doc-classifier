-- -> ~/rcr/cohort/kx_ip_admissions.csv   (KX inpatient admissions; one row per admission)
WITH hosp(hospital_uid) AS (VALUES ('vZmEPseTKP3vS3DrZzrv') /* add EHBR / other MRD hospital uids */)
SELECT a.uhid, a.encounter_id, a.admission_date_time, a.admission_type, a.encounter_type, a.patient_type, a.admit_source,
       a.admitting_department_name, a.treating_department_name, a.treating_sub_department_name,
       a.admitting_doctor, a.current_treating_doctor,
       a.admitting_doctor_speciality, a.current_treating_doctor_speciality,
       a.payer_name, a.payer_type, a.payer_group, a.scheme, a.sponsor_name, a.status
FROM kx_ip_admissions a JOIN hosp h ON h.hospital_uid = a.hospital_uid
WHERE a.uhid IS NOT NULL
ORDER BY a.uhid, a.admission_date_time
LIMIT 500000;
