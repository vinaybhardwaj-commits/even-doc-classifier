# R11 Step A report (stopped for decision; Step B not started)
Model that served me: Sonnet 5.5 (global.anthropic.claude-sonnet-5-5).

**Set:** 150 handwritten EHBR pages (1 per file, none excluded) + 50 Kannada pages. EHBR holds only 6 Kannada pages, so the Kannada set is from EHRC Opus reads (mostly printed forms). Reference = Opus read. Page ids are 0-based PDF indexes.
**Metric:** median CER (%), markup stripped. Drug% = share of Opus drug names found (82 pages). Loop% = pages with CER>100.

| Model (where) | CER hw | CER kn | Drug% | Loop% | pages/h | $/1k pages |
|---|---|---|---|---|---|---|
| MedGemma r7 full (Modal A100) | **16.2** | 16.9 | 71.9 | 0 | 1826 | 1.37 |
| MedGemma r7 tiled 2:1 / 3:1 | 25.3 / 28.5 | 22.9 / 17.3 | 71 / 69 | 1 | 793 / 694 | 3.15 / 3.60 |
| Kimi-K2.5 (Bedrock) | 19.3 | 11.7 | 74.3 | 6.7 | n/a (7.4 s/page) | n/a (4.3k in, 0.9k out tok) |
| Qwen3.5-397B FP8 (4xH200) | 20.2 | 27.2 | 67.7 | 4 | 6295 | 2.89 |
| Chandra OCR 2 (H100) | 20.5 | 5.0 | 48.9 | 0 | 7510 | 0.53 |
| Qwen3.5-27B (H100) | 20.8 | 75.1 | 57.4 | 11 | 2302 | 1.72 |
| Qwen3.5-122B (2xH100) | 22.9 | 36.3 | 64.0 | 16 | 4767 | 1.66 |
| Qwen3.6-35B-A3B (H100) | 23.2 | 56.6 | 58.9 | 9 | 7930 | 0.50 |
| Qwen3-VL-235B (Bedrock) | 24.4 | 66.5 | 61.7 | 0 | n/a | n/a (6 pages failed) |
| PaddleOCR-VL 1.6 | 31.2 | 100 | 27.1 | 15 | 16419 | 0.15 |
| Gemma-3-27B (Bedrock) | 33.9 | 75.6 | 40.3 | 1 | n/a | n/a (10 failed) |
| dots.mocr | 35.0 | 4.0 | 46.4 | 7 | 8164 | 0.48 |
| Mistral-Large-3 (Bedrock) | 43.5 | 59.4 | 43.6 | 3 | n/a | n/a |

**Finding:** no open reader beats MedGemma r7 full page; best open is 4.0 points worse (397B), well short of the >3 point win needed. Step B base stays MedGemma. Zero-shot tiling is worse (25 vs 16): the stitch and band squash are untrained, so tiling needs training to pay off. Ruled forms make most models loop on empty rows (Qwen 9-16%).
**Chandra licence:** modified OpenRAIL-M; weights free for research, personal, startups under USD 2M funding/revenue; not for use competing with Datalab's API. Needs a commercial licence for Even. dots.mocr MIT; Paddle, Qwen Apache-2.0.
**Spend:** Modal about USD 13 inference (397B alone 8.9, mostly the 1.26k s download) plus image builds and idle time; Bedrock tokens not priced. Under the USD 60 cap.
**Not done:** Bedrock pages/h and USD (no price list); Qwen3-VL and Gemma had failed pages (scored as empty). Weights volume mrd-r11-weights (about 700 GB) is still on Modal and should be deleted when you confirm.
**Awaiting decision:** go to Step B with MedGemma (EHRC Opus reads still finishing).
Data and outputs: ~/rcr/r11/ (off-repo, PHI). Code: medgemma/r11_*.py.
