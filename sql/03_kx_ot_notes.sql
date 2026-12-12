-- -> ~/rcr/cohort/kx_ot_notes.csv   (OT notes: procedure names per admission; no note text, no template JSON)
WITH hosp(hospital_uid) AS (VALUES ('vZmEPseTKP3vS3DrZzrv'))
SELECT o.uhid, o.encounter_id, o.surgery_name, o.surgeon, o.template_name, o.g_creation_time, o.status
FROM kx_ot_notes o JOIN hosp h ON h.hospital_uid = o.hospital_uid
WHERE o.uhid IS NOT NULL AND o.surgery_name IS NOT NULL AND o.surgery_name <> ''
ORDER BY o.uhid, o.g_creation_time
LIMIT 500000;
