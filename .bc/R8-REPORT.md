# R8 report (Sonnet 5.5, claude-sonnet-5-5) — STOPPED at budget gate
## Spend / gate
Modal December metered cost 1,509.12 (credits -1,480.78; billed 209.68). Either figure + $50 > $100, so no GPU job was started (P1 and round 8 not run). Nothing of mine is running.
## Verified labels (CPU only; outputs in ~/rcr/medgemma/r8/)
| job | source | count |
|---|---|---|
| form | title_rule | 46,963 pages, 142 form codes (5,982 pipeline pages rejected by the exclusion list) |
| form | review / continuation / ink-blank | 0 (inputs missing) |
| identity | kx uhid+name | 21,928 pages |
| identity | kx sex / ip_number / age | 15,614 / 1,195 / 9 ; dates 0 |
| terms | ddi / cdmss | 0 (no vocab exports) |
| text | two_teacher | 0 (62,698 single reads dropped) |
Verified-vs-teacher: verified uhid beats Sonnet on 3,032 pages and Opus on 400. Form disagreement table is empty (no independent teacher labels in the pipeline files).
## Fix made
teach reads use patient_name / bare-digit uhid / age_sex, so verify.read verified 0 pages. Added norm_read_identity in cycle/verify.py (+ test). 43 tests pass. Opus refuter review not run (needed before any training).
## Step 5 (measure on keys)
Overlap with the fixed keys is 0 by design (the exclusion list removes key pages from verified outputs). Measuring needs a measure-only path that writes no training rows; not built.
## P1 / Round 8
Not run (budget). Next: re-authenticate gcloud for review decisions, build blank votes + ink, export DDI/CDMSS vocab, and get approval to exceed the monthly cap.
