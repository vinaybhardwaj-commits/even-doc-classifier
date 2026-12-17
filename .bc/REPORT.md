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

## Orchestrator decisions applied (16 Dec 10:50) and Step B progress
- Weights volume `mrd-r11-weights` cleaned: Chandra, Paddle, Qwen3.5/3.6 deleted; only dots.mocr kept (re-fetched, about 6 GB).
- **Proposal for R12:** dots.mocr (MIT licence) as the Kannada printed-page reader candidate. Step A: Kannada CER 4.0% vs MedGemma r7 16.9% (Kannada set is mostly printed forms, so this is not a handwriting claim); 8,164 pages/h on one H100, USD 0.48 per 1,000 pages. It loops on ruled handwritten sheets (7%), so use it for printed Kannada only and compare it in R12 against Chandra-free options on the kn100 key.
- Step B base: MedGemma r7 (continuation adapter, lr 3e-5, 2 epochs). Training is gated on `~/oc/ehrc-readpend/.bc/ehrc-readpend.done` or 17:30 IST; watcher `/tmp/r11_gate.sh` builds, uploads and spawns.
- Training set (EHBR part built): 6,638 handwritten full-page read rows (Opus reads only, 347 files) + 3,000 page-model and 600 plain-read replay rows from r7 (form/blank/identity must not regress). hw-own-holdout: 1,091 pages in 52 files (sha[:8] % 10 == 0), never trained. Step A bake-off files are not held out (inference-only comparison). Tiled bands are not trained: aligning the Opus text to bands needs line boxes we do not have; zero-shot tiling was worse (25 vs 16 CER).
- r7 baseline on the new eval (300 holdout pages + 50 OCR-200 handwritten): CER 15.6% / 18.1%. Vocabulary snap (DDI table pack lexicon, distance 1-2, unique candidate, field cue required): 63 changes on the holdout, 17 fix a word, 6 break one, median CER unchanged at one decimal. Confidence (token-logprob per line): r7 cannot keep any line set at CER <= 3% on the dev half; at <= 5% it keeps 9%, but that transfers badly to the test half (8.7%).
- Lab lexicon is a proxy (lab parameter names from the Opus/Sonnet reads, 195 words): no CDMSS lab-name export was found on t4.

## R11 final evals on ft/26b-r11 (17 Dec; finish lane, model that served: Sonnet 5.5, global.anthropic.claude-sonnet-5-5; no retraining)
Adapter = r7 continuation, 2 epochs, lr 3e-5, Opus-read handwriting + r7 replay. Evals on Modal mrd-medgemma ReaderA100 (1 GPU per run, 2 at once); 2,819 pages/h on the handwriting eval.
| set | r7 (full-page, median CER %) | r11 | r11 + vocab snap |
|---|---|---|---|
| hw-own-holdout (300 pp, 89 files never trained) | 15.6 | **9.1** (mean 11.6) | 9.1 (48 snaps: 17 fix, 11 harm) |
| OCR-200 handwritten (50 pp) | 18.1 | **13.6** (mean 18.2) | 13.6 (5 snaps: 1 fix, 2 harm) |
Gap to Opus (~1%) is not closed. Vocabulary snap is net-neutral on median CER: do not enable it as is (lab lexicon is a proxy, no CDMSS export).
**Per-line confidence** (token logprob, threshold on dev half, reported on test half): CER <= 3% not reachable by either score; min-prob at CER <= 5% keeps 19.1% dev / 18.1% test (r7: 9% / 8.7%); at CER <= 10% keeps 30% (test CER 7.8%). So MedGemma R11 cannot yet replace Opus on most handwritten lines; roughly 1 in 5 lines can be kept at ~5% CER.
**EHRC blind key (agreement with our labels, same scorer as r7; not Opus-truth accuracy):** r11 180/200 = 90.0% (92.3% on decided, UNSURE 4, blank recall 16/23) vs r7 181/200 = 90.5% (91.4%, UNSURE 1, blank 14/23). Drop 0.5 pt: within the 1 pt limit. EHBR blind 164/197 vs r7 163/197. Identity wrong-rates not worse on EHRC; EHBR better. Not a promotion test (classifier lane r9-cls owns that).
**Not done:** tiled training (no line boxes), CDMSS lab lexicon.
**R2:** box:tailnet-box/models/medgemma-mrd/11-26b (adapter 74,403,016 B sha256 e54aa2c5de642a2eeabeefb6c5f8bb1052206fe9396613d164dd6edee4e642de + manifest + SHA256SUMS; rclone check 0 differences) and datasets/medgemma-mrd/11 (hw train/holdout, train rows, image tars, SHA256SUMS; 0 differences). Merged model stays on Modal volume ft/26b-r11. Local: ~/rcr/r11/eval/r11*.jsonl, ~/rcr/medgemma/r5/out_ft_26b_r11c.jsonl.
**Spend:** about 2,800 A100 s of inference (~USD 2, list price), plus cold starts. Nothing left running.
