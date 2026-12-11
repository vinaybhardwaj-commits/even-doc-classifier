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
