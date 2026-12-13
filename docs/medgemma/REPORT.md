# medgemma-mrd-build report, 11 Dec 2026
Served by: Sonnet 5.5 (claude-sonnet-5-5). Branch medgemma-mrd-build, committed, not pushed. Numbers: results/MEDGEMMA-2026-12-11.md. Modal app `mrd-medgemma` (own volumes; vr-medgemma2 untouched). GPU spend about USD 100 of 200 (estimate, list prices); round 3 still training.

**Built:** vLLM app (E4B, 26B-A4B, control), LoRA trainer (NaN guard), file-split train builder (0 bench-file overlap, bench files excluded), `MedGemmaFT` engine "medgemma-ft" + router overrides + CLI flags (`--medgemma-key ft/26b-v1 --medgemma-read ... --medgemma-extract ...`), 68 tests pass.

**Zero-shot** E4B: median CER 30%, field acc 70%; 26B: 20%, 81%; both loop to the token cap on 25-28% of pages. Control Gemma 4 E4B: 37%, 47%.

**Fine-tuned (5,000 pages) vs Sonnet/Opus** (median CER / field acc, 200 pages):
- Sonnet 3.5% / 95.2%; Opus 1.1% / 95.5%
- E4B 16.2% / 84.8%; E4B 14k pages 16.4% / 86.0%; control E4B 19% / 70%
- **26B 12.3% / 89.8%** (9 loop pages)
Per type, 26B vs ref: printed 5.0%/96.6% (Sonnet 0.8/97.5); handwritten 15.6/84.0 (Opus 3.4/92.8); tables 29.2/92.1 (6.8/97.5); outside reports 2.3/81.0 (1.0/81.0); Kannada 20.6/82.9 (3.8/87.8).
Extraction 26B vs Sonnet: prescription patient/uhid 1.00/1.00 (same), doctor 0.91 (1.00), medicines 0.82 (0.87); discharge dates 0.69/1.00 (0.92/0.92), medicines 0.92 (0.96); lab name+value 0.89 (0.95).

**Cost:** A100 batched, 26B 0.0012 USD/page (2,100 pages/h), E4B 0.0010 (2,500/h); extract 0.0007/0.0003 per doc. Sonnet 0.021, Opus 0.036.

**Can take now:** no page type is within 1 point on CER. Closest and usable behind a spot-check: prescription and discharge identity/date extraction, outside-report reading (field acc equals Sonnet). Not yet: handwriting, tables, Kannada, and anything that loops (4.5%).

**Next:** round 3 (16,000 pages incl. Max-lane charts/handwriting/375 Kannada): 26B ft/26b-v3, E4B ft/e4b-v3, ready in about 4 h; eval with `python medgemma/run_bench.py <name> ft/<dir> A100 both`.

---
## Round 5 continuation, 12 Dec 2026 (Sonnet 5.5, claude-sonnet-5-5)

**Gated Nayana Kannada pull: BLOCKED, not a code problem.** Token in ~/.huggingface/token (HF user vrbeven) downloads READMEs only; every data file of all 6 repos (Nayana-DocOCR-kn-14k-v2-arxiv, Nayana-OCR-kn-1-tar, Nayana-OCR-kn-86k-v2-arxiv, Nayana-DocOCR-bn-gu-hi-kn-15k-v1-pubmed, NayanaDocs-Indic-45k-webdataset, meharuhanzz/OCR-Bench1000-Kannada) returns 403 GatedRepoError: "access request awaiting review from the repo authors". The 07:59 check most likely hit a public README. Needs the authors to approve (or another approved account). Volume mrd-kannada-data still holds only nayana_corpus (86 parquet, 39.7 GB) and empty dirs for the other 5. Ready script: `HF_TOKEN=$(cat ~/.huggingface/token) modal run medgemma/mrd_nayana_gated.py` (kn parts only, ~85 GB, CPU). Round 5 does not depend on it.

**Outside-report 99.7 -> 91.9 (26b-v3 -> v4) is "row layout", not reading.** CER 12.6 -> 12.8, field acc 81.0 = 81.0, no loops. Row layout is mean over the 11 of 20 pages with reference table rows; 10 of them are unchanged (1.00 or +-0.02). One page (19 reference rows) went 1.00 -> 0.00: v4 collapsed the table into 5 long run-on lines (avg 97 chars; reference 60 short lines), so no row matched at fuzzy 80. CER on that page is poor either way (0.56 v3, 0.59 v4). A single-page flip on n=20, not a systematic drop. Likely cause (hypothesis, not tested): v4 added 8,000 synthetic + 3,000 Mozhi + 1,500 crop pages, all flowing text, so the model sometimes flattens tables. Round 5's page_v1 transcription target keeps teacher line breaks; check row layout on tables in the r5 eval.

**Round 5 training (launched by the previous agent 07:42, still running):** ft/26b-r5, H100, init ft/26b-v4, lr 7e-5, 1 epoch, 1663 steps, loss 0.26 -> 0.149 at step 220, 0 NaN, seg_bad 0. ~19 s/step => ~8.9 h total, but the function timeout is 6 h (~step 1120). The adapter is checkpointed every 100 steps to adapters/ft/26b-r5-step, so the plan is to resume with --init ft/26b-r5-step --skip <steps*16> at the timeout (optimizer state and LR schedule restart; noted in the model card). H100 about USD 4/h, so about USD 35 for the round.

**Round 5 first run hit its 6 h function timeout (13:42 IST) at step ~1170 of 1663** (loss 0.113-0.125 from step 600 on, 0 NaN, 7 over-length skips). Last checkpoint step 1100 (backed up as adapters/ft/26b-r5-s1100). Resumed 13:47 IST: `--init ft/26b-r5-s1100 --skip 17607 --lr 2e-5` (lr ~ where the cosine had decayed to at 66%; AdamW state and warmup restart; ~70 steps of the first run, 1100-1170, are redone). ~563 steps, ~3 h. Output ft/26b-r5. Log ~/rcr/medgemma/train_26b_r5b.log.

### Round 5 result (ft/26b-r5, preserved R2 models/medgemma-mrd/5-26b/, registry updated), 12 Dec 2026
Trained 26,604 rows (20,929 page_v1 rows from 23,057 selected EHRC/EHBR pages + 5,675 Kannada synthetic/Mozhi/crop rows), 1 epoch, init 26b-v4, 1,663 steps in two runs (see above; 1,100 + 563). Final loss ~0.11-0.12, 0 NaN. **Note: the brief said 41,823 pages; the assembled train set has 23,057 selected pages (20,929 page rows). I did not find where 41,823 comes from; confirm if the larger set was meant.**
Harness `medgemma/run_r5.py` (the model only knows the page_v1 prompt; text/fields are read out of its JSON). Legacy benches, 26b-v4 -> r5 (200 OCR pages): mean CER 19.4 -> 42.0%, median 9.4 -> 14.7%, field acc 90.4 -> 88.7%, row layout 79.7 -> 71.9%; 7 pages at the token cap (v4: 3) and 12 with no transcription extractable from the JSON (counted as empty, which inflates mean CER; outside_reports mean 154.8% is runaway pages, median 2.6%). By type, median CER r5 vs v4: printed 4.5/4.0, handwritten 18.9/16.8, tables 27.9/30.5, outside 2.6/1.2, poor scans 5.9/9.1, kannada 26.4/28.3 (Sonnet 0.8/12.1(hw)/6.8/1.0/3.7/3.8). Field acc beats Sonnet on poor scans (92.9 vs 89.3) and outside reports (85.7 vs 81.0). Extraction bench worse than v4 (discharge dates 0.00, lab name 0.46): the model routes pages to specific form codes (ABG report, discharge handover...) and emits that form's field set, so the bench's coarse type does not match; confounded, not a clean extraction loss. No page type is within 1 point of Sonnet/Opus.
**Kannada held-out (kn100, 100 real pages):** median CER 26.4% (v4 28.8, v3 29.9); Kannada-char CER median 12.5% (v4 18.4), mean 34.0% (v4 65.2); loops 2 (v4 4, v3 8). Best Kannada result so far.
**Blind lane keys (600 pages, page_v1 output):** 30 pages (5.0%) unparsed (23 hit the 5000-token cap; 7 stopped with invalid JSON). Form code agrees with our pipeline labels on 287/358 decided pages (80.2%; this is agreement with our own labels, not truth: the blind key has no form_code, so score_r5.py's form_acc is meaningless, it scores 0.000 even for our pipeline); 20 pages UNSURE; blank recall 10/13. **Identity vs blind key, wrong value (not empty): EHRC patient UHID 8/116, name 20/143; EHBR UHID 14/78, name 23/146.** Phantom UHID where the key has none: 5 (EHRC), 17 (EHBR). Part of this may be key noise, but UHID wrong-value rates of 7% and 18% mean identity must not be taken from this model unchecked.
**Verdict:** round 5 improves Kannada and form-routing/blank/identity as one call, but regresses plain transcription (median CER) and truncates more. Not production. Next steps if continued: cap/clean transcription length in the page_v1 target (7 token-cap pages), fix scorer form_acc (use our labels as reference), then a UHID check against the blind key.
**GPU spend this session (estimate, list prices, unverified):** H100 ~9 h ~USD 36 + A100 evals ~USD 6 = ~USD 42. Cumulative for the lane not re-added from billing; earlier estimate was ~USD 100 by round 3 plus rounds 3-4, so well inside the USD 500 cap. All my apps stopped (training finished, evals ephemeral).

## Round 6 results (13 Dec 2026, scored with loop guard on; model `ft/26b-r6`, R2 `models/medgemma-mrd/6-26b/`)
OCR-200 (mean/median CER, field acc, layout): r6 20.5/11.3, 91.1, 77.6; v4 19.4/9.4, 90.4, 79.7 (guarded 25.8/10.4); r5 42.0/14.7, 88.7, 71.9 (guarded 21.9/14.5); Sonnet 9.3/3.5, 95.2, 86.4; Opus 10.6/1.1, 95.5, 93.4.
Per type median CER r6 vs v4: printed 2.7 vs 4.0 (better), handwritten 18.0 vs 16.8, tables 27.4 vs 30.5, outside reports 2.8 vs 1.2 (layout 99.3), poor scans 8.8 vs 9.1, Kannada 21.9 vs 28.3.
kn100: Kannada-char CER median 12.2% (r5 12.5, v4 18.4), 0 loops; overall median CER 36.3% (r5 26.4) - cause not yet analysed.
Blind keys vs OUR labels: EHRC form agree 90.8% (r5 88.1), UNSURE 43; EHBR form agree 50.8% (r5 72.4) - WORSE; EHBR wrong UHID when answered 29.0% (r5 19.7) - WORSE; EHRC wrong UHID 6.2% (r5 7.3); names wrong 14%/17%; unparsed 6 (r5 22), token cap 0 (r5 17).
Extraction (docs-api 79): LAB_REPORT 0.95/0.83/0.80/0.50/0.50 (v4 0.91/0.77/1.00/0.91/0.91); DISCHARGE_SUMMARY weaker on two fields (0.00) vs v4; no unparsed.
Verdict: r6 fixes the r5 OCR collapse (mean 42->20.5, loops 0) and keeps the Kannada gain, but does not beat v4 on median CER or extraction, and regresses EHBR form/UHID. Not production.
Training: two legs (ap-iIqUOgREsvaFkYZJi8abqC to step 1740, cancelled externally; ap-HqckbILuYbKsY2xChz810g resumed from 1700), ~14.5 H100 h at list price ~USD 57 plus ~USD 12 evals (estimates, unverified).
