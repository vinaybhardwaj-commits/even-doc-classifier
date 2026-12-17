# R12 Kannada report
Model: Sonnet 5.5 (global.anthropic.claude-sonnet-5-5).

**Set (13,945 rows):** own scans 6,414 rows (2,567 pages x2 + plain; Opus reads), earlier own 151, synthetic 2,214, Mozhi 1,487, Nayana 600 (ungated only; 6 gated repos still 403), r7 replay 3,079. No Kannada handwriting set found; OCR-Bench1000 not pulled. Holdout: 273 pages / 224 files, never in r7 training.

| Kannada CER mean / median | r7 | r12 | dots.mocr |
|---|---|---|---|
| kn100 | 29.2 / 6.0 | 59.2 / 1.8 | 54.4 / 20.0 |
| kn-own-holdout | 30.1 / 11.6 | 9.5 / 0.5 | 35.7 / 14.5 |

kn100 mean is worse from 8 runaway pages (>100%); excluding >300%: r12 20.3 vs r7 24.9. Loops: holdout 1 vs 12.
**Form check, EHRC blind:** 83.0 -> 81.0 (-2.0, fails the 1-point rule). r12 not promoted for form; Kannada reader use only.
dots.mocr does not beat r12 by >3: no routing.
**Spend (mrd-*):** training 18,714 s H100 (~USD 20), evals/CPU ~USD 9 est. R2: models/medgemma-mrd/12-26b, datasets/medgemma-mrd/r12 (checksums, rclone check 0 diffs).
