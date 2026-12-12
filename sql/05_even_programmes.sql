-- UNVERIFIED: I do not know which table holds programme / clinical-pathway enrolment. Fill in from 00_discover, then run.
-- Wanted: kx_uhid, programme (or pathway), enrolled_on, status, ended_on.  -> ~/rcr/cohort/even_programmes.csv
-- SELECT i.kx_uhid, p.<programme_name> AS programme, p.<enrolled_at> AS enrolled_on, p.<status> AS status, p.<ended_at> AS ended_on
-- FROM individuals i JOIN <programme_table> p ON p.<individual_key> = i.uid
-- WHERE i.kx_uhid IS NOT NULL LIMIT 500000;
SELECT 'TODO: programme table not identified' AS note;
