# EHRC paper v4: untitled pages re-read by the vision panel (10 Dec 2026)

The 6,402 EHRC pages without a usable printed title were re-classified with the 9-model panel and the 142-form catalogue. The 37,199 title-rule pages are unchanged. Labels: gs://clinical-infra-mrd-drive-mirror/work/v4/final_labels_v4.jsonl (43,601 pages). Scripts: classifier/panel/panel_run.py, assemble.py.

| How decided | Pages | Expected accuracy (200-page replay) |
| --- | --- | --- |
| Printed title (unchanged) | 37,199 | 97% |
| Cheap tier, >= 80% of 7 models agree | 3,092 | 95.5% |
| Full panel, >= 60% of 9 agree | 1,144 | 96.4% |
| No 60% majority: Opus's vote | 2,166 | 92.1% |

Escalation ran higher than on the 200-page sample: 52% of untitled pages went to Sonnet and Opus (sample: 33%), and 34% ended on Opus's vote (sample: 19%). Real untitled pages are harder than the answer-key sample.

951 of 6,402 untitled pages changed form vs v3. Main moves: pages v3 called blank now get their form (blank is a flag, not a type), and the 8 new forms take pages from generic buckets:

| v3 -> v4 | Pages |
| --- | --- |
| BLANK_OR_STRUCK_THROUGH -> INVESTIGATION_LOG | 132 |
| HANDWRITTEN_NOTE_UNTITLED -> INVESTIGATION_LOG | 61 |
| INPATIENT_CHECKLIST -> INVESTIGATION_LOG | 58 |
| ER_ASSESSMENT_AND_OBSERVATION -> ER_INITIAL_ASSESSMENT_DISCHARGE | 55 |
| OPD_RECORD -> CROSS_CONSULT_REPLY | 36 |
| HANDWRITTEN_NOTE_UNTITLED -> CROSS_CONSULT_REPLY | 34 |
| EMR_PRINTOUT_CONTINUATION -> DISCHARGE_SUMMARY | 34 |
| BLANK_OR_STRUCK_THROUGH -> REGULAR_DRUG_PRESCRIPTIONS | 32 |
| HANDWRITTEN_NOTE_UNTITLED -> OPERATIVE_NOTE_HANDWRITTEN | 30 |
| BLANK_OR_STRUCK_THROUGH -> IV_INFUSION_THERAPY | 26 |

Level-1 shifts across all 43,601 pages: PATIENT_CHART +310, BLANK -215, CLINICAL_NOTES -172, PROCEDURE_RECORD +52, ADMIN_RECORD -46, DISCHARGE_SUMMARY +45.

Cost (tokens measured per page x list prices): about $270. Verified prices (Gemini flash/flash-lite, Kimi, Qwen3-VL, Gemma 3, Mistral Large 3): about $156. Unverified prices (Nova Pro, Sonnet 5.5, Opus 5.5): about $112.

Open: INVESTIGATION_LOG took 251 pages in one run; spot-check it before relying on it. Blank flags for these pages come from the blank vote, still to be run.

## Checks, 10 Dec afternoon

**Held-out accuracy.** Opus 5.5 labelled 200 fresh untitled pages blind (none in the old answer key). v4 agrees on 92.0% of forms (93.5% at level-1 class). By path: cheap tier 90.9% (n=99, independent: Opus did not vote there), full panel 93.1% (n=29), Opus vote 93.1% (n=72, not independent). Estimated whole-corpus accuracy: about 96% (37,199 title-rule pages at 97%, 6,402 untitled at about 91-92%).

**Investigation log spot-check.** Opus audited 60 of the 263 pages filed as INVESTIGATION_LOG: 60 correct (grids of tests sent and results, mostly few entries with unused rows struck).

**Blank flags.** 7 non-Claude models voted on all 6,402 untitled pages; a page is flagged when 4 or more say blank or struck through. 801 pages flagged (12.5%). Of the 680 pages v3 called blank, 501 are flagged and 179 are not (partly filled); 300 pages v3 gave a form are now flagged blank. Title-rule pages are not yet checked.

**Discharge completeness (ruling 9 Dec: every discharge summary must contain advice).** Gemini flash read all 1,216 discharge-summary pages in 993 scanned files: 833 pages carry advice. 237 files (23.9%) have no discharge-summary page with advice; 21 of these have no page that looks like a discharge summary body at all. Upper bound: advice printed on a page filed under another form is not counted. File ids: gs://clinical-infra-mrd-drive-mirror/work/v4/discharge_without_advice.jsonl.

## Discharge advice: patient-level confirmation (10 Dec 2026)

Rule (V, 9 Dec): every discharge summary must carry advice on discharge.
The vendor scans one document per PDF, so advice is often filed as a separate document for the same patient.

| Step | Files |
|---|---|
| Discharge summaries with no advice on any DS page in their own file | 237 (of 993) |
| Cleared: advice found on another page of the same file | 5 |
| Cleared: advice found in another document of the same patient (2,696 sibling pages read, Gemini flash) | 226 |
| **Confirmed missing advice** | **6 files, 4 patients** |

Where the sibling advice sat: a separate discharge-summary document (225), Pulse prescription printout (16), discharge handover form (12), untitled handwritten note (10), DAMA form (4).
IDs only: `gs://clinical-infra-mrd-drive-mirror/work/v4/discharge_without_advice_confirmed.jsonl`.
Scripts: `classifier/panel/discharge_check.py`, `discharge_confirm.py`, `discharge_siblings.py`.
