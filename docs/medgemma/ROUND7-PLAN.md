# Round 7 plan (diagnosis only; written 13 Dec 2026 by cb-medgemma-mrd-br, Sonnet 5.5). No GPU was used for this. All numbers from local eval outputs of ft/26b-r6.

## 1. EHBR form agreement 72.4% -> 50.8% and wrong-UHID 19.7% -> 29.0%
Findings
- Form: 69 of 200 EHBR predictions are form codes that are NOT in the 157-code training vocabulary (r5: 26). Top invented codes: CONSENT_ADMISSION 17, CONSENT_TREATMENT 7, CONSENT_SURGERY 7, DOCTOR_ORDERS 4. Mismatches rose 50 -> 94, and the biggest bucket is our CONSENT_HOSPITALIZATION read as CONSENT_ADMISSION (17). Snapping every invented code to the nearest valid code (rapidfuzz, offline) lifts agreement only to 57.6% (110/191), so this is part of it, not all.
- Training mix: EHBR share is unchanged (23.3% of rows, r5 23.2%). The change is the per-code cap (150 -> 740): generic consent codes grew (CONSENT_PROCEDURE_TREATMENT 147 -> 739, ICU/blood/anaesthesia ~150 -> 540-740) while CONSENT_HOSPITALIZATION stayed at 150, so the consent prior moved toward PROCEDURE_TREATMENT / invented siblings. The model also has no list of valid codes in its prompt.
- UHID: the wrong-rate rose mostly because of abstention, not new errors. Paired on the 67 EHBR keys with a UHID: r5-right -> r6-empty 15, r5-right -> r6-wrong 4, wrong stayed wrong 13. Of the 15 emptied, 8 have the confirmed aa9999/999999 shape. r6 trained UHID as null on 77% of EHBR identity rows (5,335 of 6,927; r5 69%). The nulling rule (reads disagree, or shape not confirmed 20+ times) is too aggressive for EHBR. The 13 persistent wrongs are same-shape digit misreads (e.g. 9999/999999 read with a digit changed), which only the linker/checksum can catch.
Fix
- (a) No GPU: serve with constrained decoding of form_code (vLLM guided JSON schema, enum of the 157 codes + UNSURE) and snap-to-vocab in the harness. Re-score blind keys: ~USD 4 (A100 ~0.4 h x 2 sets).
- (b) Retrain data: cap per code at 300 with sqrt-style balance (not flat 740), put the code list in the system prompt, and merge/alias the near-duplicate consent codes in the label set. Null UHID only when two independent reads disagree AND the shape is unconfirmed; keep the Opus/majority read when the shape is confirmed (recovers ~half of the EHBR emptied cases).
- (c) Keep identity validation in the linker (unchanged): the model's UHID is never trusted alone.

## 2. Discharge-summary docs-api: uhid and admission_date score 0.00 (n=7 each)
Findings (35 discharge docs, 13 with a reference admission date)
- r6 outputs `"fields": {}` or `"fields": null` on these pages. 7/35 are "unparsed" because fields is null (the harness requires an object); 6 of the 13 dated docs are unparsed and 7 return empty fields. v4, with the extraction prompt, returned the date for 8 of 13. Identity dates are often present (identity.dates holds the date) but are not mapped into admission_date.
- Training cause: only 13,425 of 39,666 pages (34%) carry fields; the other 25,917 rows show `"fields": null` with loss masked. In the 1,537 discharge pages that do have fields, admission_date is null in 743 (48%) and UHID is nulled in 969 (63%), so the model learned to leave the fields empty on any page whose date or UHID is not obvious (page 2+ of a document).
Fix
- Do not train page_v1 as the extraction path. Keep the plain extraction prompt rows (as v4) in the mix, and run extraction as a second call with the extraction prompt (v4 got 0.91 on discharge identity fields). In page_v1 rows force `fields` to be an object (train `{}` explicitly, never null) so parse never fails.
- Only train nulls for admission/discharge date when the document's first page was seen; drop non-first pages from the DS fields rows or give them the document-level values.
- Cost: no extra GPU beyond item 4 (data change only). Interim, no GPU: harness fallback maps identity.dates to admission/discharge date and treats fields:null as {}; re-score docs-api 79 from cached raw (local, free).

## 3. kn100: overall CER 36.3% while Kannada-character CER 12.2% (best)
Findings
- 14 of the 100 pages have an empty transcription (r5: 4). Each scores CER 1.0 and together they carry 14.0 of the 43.3 total CER-sum (r5's 4 empties: 4.9). Excluding the empties the median is 31.6% (r5 26.4%).
- Pages split in half: 43 Kannada-heavy pages (median CER r5 11.0%, r6 14.8%, Kannada-char CER 6.6 / 6.2%) and 57 Latin-heavy/mixed pages (CER 45.4 / 46.3%, Kannada-char CER 37.6 / 35.4%). The overall median is therefore decided by the mixed Aadhaar/form-style pages, where both rounds are poor, and the 10 extra empties. Length ratio output/reference is 0.99 for both, so truncation and loops are not the cause (0 loops, all finish=stop). Bracketed notes like [handwritten, uncertain] appear on 47 pages but the reference has them on 67, so they do not explain it.
- I cannot say why the 14 are empty: the kn100 outputs keep only the extracted text. Likely candidates: blank=true rows (771 trained blanks) or null transcription; the plain-prompt rows were meant to protect this.
Fix
- Step 0 (~USD 1-2 on A100, 100 pages): re-run kn100 for r6 saving the raw JSON to see the 14 empties; harness fallback to a plain-prompt read when page_v1 returns blank/empty transcription for a non-blank page (no retrain).
- Retrain: add mixed Latin/Kannada form pages (Aadhaar, hospital forms) to the Kannada rows; weight transcription x3 only where the teacher read is Opus.

## 4. Round 7 cost estimate (H100 ~USD 3.95/h, A100 ~USD 2.5/h list prices, unverified; r6 ran 15.6 s/step)
| item | GPU | est. USD |
|---|---|---|
| Steps 0 and 1a/2/3 harness fixes + re-score (inference only) | A100 ~2.5 h | ~8 |
| Round 7 continuation from r6, 1,200 steps with fixed data (item 1b, 2, 3) | H100 ~5.2 h | ~21 |
| Full eval of round 7 (blind 600, OCR 200, docs-api 79, kn100) | A100 ~2.4 h | ~12 |
| Total (alternative: retrain from v4, 3,334 steps, +USD 36) | | ~41 (77) |
Decide after step 0 and the harness-only re-scores: if constrained decoding + fallback recover EHBR form >=70% and discharge fields, round 7 may be unnecessary for those; training is still needed for the data fixes in items 1b, 2 and 3.

## Step A results (13 Dec 2026, no training; ft/26b-r6, redeployed mrd-medgemma with an optional `guided_json` argument, backward compatible)
| check | before (r6) | with harness fixes | rule |
|---|---|---|---|
| EHBR form agreement vs our labels | 50.8% | 76.8% (enum-constrained form_code, 7 snapped; unparsed 0) | >=70% PASS |
| EHRC form agreement / blank recall | 90.8% / 18 of 24 | 94.5% / 23 of 24 | |
| EHBR / EHRC identity (guided run) | UHID right 44/90, wrong-rate 29%/6% | guided run abstains much more (UHID right 28 / 54, empty 40 / 57): use the UNGUIDED read for identity, guided only for form_code (two calls) | |
| DISCHARGE admission_date / discharge_date (plain extraction prompt as a second call, name ft_26b_r6e) | 0.00 / 0.00 | 0.54 / 0.58 (v4: 0.54 / 0.83) | >=0.85 FAIL |
| kn100 median CER (all 100) | 36.3% | 33.3% with plain-prompt fallback on empties (Kannada-char CER median 6.9%) | |
Corrections to the diagnosis: the plan said v4 with the extraction prompt gets 0.91 on discharge dates; that was wrong (v4 admission_date is 0.54, discharge_date 0.83). The kn100 empties are the model answering blank=true (6) or an empty/null transcription (8) or loops at the cap (2) on real pages; the plain-prompt fallback recovers all 16.
Lab report extraction with the plain prompt is worse than page_v1 for r6 (test_name+value 0.54 vs 0.50 page_v1, v4 0.91), prescription date 0.23 (v4 1.00): the plain extraction rows were diluted in r6 (8.4k plain read rows but no extraction-prompt rows). Round 7 therefore keeps/adds the plain extraction rows.
Rule outcome: discharge dates miss 0.85 -> launch round 7 (B). A step-A GPU spend of about USD 1.3 (A100, 1,860 s).

## Step B launched (13 Dec 2026)
Rule outcome: discharge dates 0.54 / 0.58 < 0.85, so round 7 trains. Data: build_r7.py (cap 100 + 2*sqrt(n-100) per code instead of 300 + sqrt, because 1,200 steps = 19.2k rows; cap 300 gave 24k pages; 13,311 pages, EHBR 3,267 = frozen round-6 records because the EHBR source files were removed after round 6, 276 EHBR UHIDs restored from the page-level link read; majority vote never triggered), 19,352 train rows = 1,209 steps: 13,059 page_v1 rows (code list in system prompt, transcription x3 only on Opus-teacher pages, `fields` never null), 2,000 plain extraction rows (697 discharge summaries), 2,618 plain read rows, 1,675 Kannada pages + their plain rows. Images are referenced from the r6/v3/v4 volume directories (no copy). Init ft/26b-r6, lr 3e-5, 1 epoch, H100, 24 h timeout, out ft/26b-r7. Eval prompt: MG_R7=1 (same system text).

## Classifier scorecard (re-centred 13 Dec 2026): form type vs the blind Opus truth (student/data/manifest.jsonl blind_truth), `medgemma/score_cls.py`
Only the 200 `blind_rcr` pages have been run through MedGemma (the other 200, `blind_x`, were not in the eval list and 144 of the 400 blind pages appear in the r5/r6 training sets, all of them in `blind_x`; the 200 evaluated pages have 0 page and 0 file overlap with the r5/r6/r7 sets, so these numbers are clean). UNSURE counts as wrong in "all". Pipeline = the current label on the same pages (its decided_by gives the title-rule split).
| engine (200 pages) | acc all | UNSURE | acc when answered | untitled pages (104, not decided by title rule): acc / UNSURE | blank recall / precision |
|---|---|---|---|---|---|
| current pipeline | 95.0% | 0% | 95.0% | 96.2% / 0% (panel_cheap 44, opus_vote 36, panel_full 24) | 6/11, 6/7 |
| r5 | 75.5% | 14.0% | 87.8% | 68.3% / 23.1% (88.8% when answered) | 4/11, 4/7 |
| r6 as served | 60.0% | 28.0% | 83.3% | 43.3% / 47.1% | 5/11, 5/8 |
| r6 + enum-constrained form_code | 70.5% | 19.0% | 87.0% | 51.9% / 35.6% (80.6% when answered) | 6/11, 6/12 |
Title-rule pages (96): pipeline 93.8%, r6+constrained 90.6%, r5 83.3%, r6 78.1%. On the untitled pages the pipeline's panel is at 96.2% against MedGemma's 51.9% (80.6% of the 64% it answers). Note the truth is Opus-based and 36 of the 104 untitled pipeline labels came from opus_vote, so the pipeline is not independent of the truth there.
