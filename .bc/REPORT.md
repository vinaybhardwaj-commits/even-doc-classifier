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
