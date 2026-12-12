-- Run first. Result -> ~/rcr/cohort/00_discover.csv (small). Finds the real table/column names for the Even groupings.
SELECT table_schema, table_name, column_name, data_type
FROM information_schema.columns
WHERE table_schema NOT IN ('pg_catalog','information_schema')
  AND ( table_name ~* '(member|account|plan|membership|programme|program|pathway|enrol|care_?manager|cm_|follow_?up|call|surgery|surgical|recommend|kx_ip|kx_discharge|kx_ot)'
     OR column_name ~* '(membership|plan_name|programme|program_name|pathway|care_manager|corporate|b2b|appropriate|surgery_recommend)' )
ORDER BY table_schema, table_name, ordinal_position;
