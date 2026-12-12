-- UNVERIFIED GUESS (table/column names). -> ~/rcr/cohort/even_membership.csv. Fix after 00_discover.
-- Wanted per row: kx_uhid, membership_id, plan_name, status, start_date, end_date, account_type ('b2b' corporate vs 'retail'), corporate_name.
-- Known from the uid map: individuals(kx_uhid), accounts, members, dpipe_member_flat.membership_id.
SELECT i.kx_uhid, m.membership_id, m.plan_name, m.status, m.start_date, m.end_date,
       CASE WHEN a.corporate_name IS NOT NULL OR a.is_b2b THEN 'b2b' ELSE 'retail' END AS account_type, a.corporate_name
FROM individuals i
JOIN dpipe_member_flat m ON m.individual_uid = i.uid          -- GUESS: join key
LEFT JOIN accounts a ON a.uid = m.account_uid                 -- GUESS: columns corporate_name / is_b2b
WHERE i.kx_uhid IS NOT NULL
ORDER BY i.kx_uhid, m.start_date
LIMIT 500000;
