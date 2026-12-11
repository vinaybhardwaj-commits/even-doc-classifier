# Student page classifier v1 (image-only, no OCR/LLM at inference), 2026-12-11

Numbers only. Truth = the LLM labels (title rule / panel / Opus vote) on the 63,581 EHRC pages, except the two blind-key rows, whose truth is the independent Opus blind key.

## Data
- Pages 63,581 from 22,144 files (Shwetha 43,601 / 19,905 files; RCR 19,980 / 2,239 files); 153 form codes, 15 families, 8 L1 classes.
- Decided by: title rule 52,945 (83%), panel_cheap 5,116, opus_vote 3,584, panel_full 1,936.
- Split by file, stratified by each file's majority form: train 47,740 / val 6,145 / test 5,948 / test_blind 3,748 pages. The 375 files containing the 400 blind-key pages (200 RCR + 200 Shwetha-side) are only in test_blind. Unit tests: tests/test_student.py.
- Classes: 124 form classes (111 real forms with >=20 train pages + 13 RARE_<family>), 8 L1 classes. A RARE_ prediction is never a decision.

## Models (Modal L4, bf16, 10 epochs, sqrt class-balanced sampling, best epoch by val)
| | A: convnext_tiny, 512px page | B: A + header-crop stream (shared backbone) |
|---|---|---|
| val form acc | 96.66% | 96.37% |
| test form top-1 / L1 acc | 96.49% / 99.16% | 96.50% / 99.02% |
| temperature (val) | 1.42 | 1.56 |
A is the reference (smaller, one image, faster on CPU). The header stream gave no net gain. efficientnet_b0 was not run.

## Coverage / precision (model A; coverage = decisions / all pages in subset; precision = correct decisions / decisions)
Threshold chosen on val UNTITLED pages only (the stricter choice): conf >= 0.947 for the 0.97 target, 0.991 for 0.99. A threshold chosen on all val pages (84% titled) is too lax for untitled pages (untitled precision 0.887 at the 0.97 target), so it is not used.

| subset (n) | top-1 | cov @thr0.947 | prec | cov @thr0.991 | prec |
|---|---|---|---|---|---|
| test all (5,948) | 96.5% | 85.4% | 99.4% | 74.8% | 99.8% |
| titled (4,995) | 98.3% | 90.5% | 99.8% | 81.5% | 99.9% |
| untitled (953) | 87.2% | 58.5% | 96.2% | 39.9% | 99.2% |
| blank (73) | 75.3% | 37.0% | 81.5% | 13.7% | 90.0% |
| test_blind all (3,748) | 94.0% | 84.4% | 98.6% | 71.7% | 99.3% |
| blind key RCR (200, Opus truth) | 89.5% | 75.5% | 95.4% | 60.0% | 98.3% |
| blind key Shwetha-side (200, Opus truth) | 74.0% | 68.0% | 88.2% | 56.5% | 90.3% |

Model B on the same thresholds: test all 88.5% cov / 99.2% prec at 0.97; blind RCR 76.5% / 95.4%; blind Shwetha 70.5% / 85.8%.
Blind-key caveats: the LLM final label differs from the key on 10/200 (RCR) and 41/200 (Shwetha-side) pages; 5 Shwetha-side key forms and 16 key pages map to forms the student cannot name (unseen or RARE). The blind rows therefore measure student-vs-Opus on hard, label-disputed pages and are below the 0.97 target; do not read the 99% test rows as the production precision.
Coverage curve (test all, calibrated conf >= t): 0.5: 98.3% cov / 97.1% prec; 0.9: 87.7% / 99.1%; 0.99: 75.4% / 99.8%; 0.999: 48.6% / 99.9%.

## Accuracy per true family (test top-1; share of pages both decided at thr 0.947 and correct)
ADMISSION_AND_ADMIN 99.9/99.7 (n=1004); DISCHARGE 99.2/99.2 (486); ORDERS_AND_MEDICATION 98.7/98.1 (694); NURSING_CHARTS 98.7/96.8 (443); ICU 98.7/94.7 (76); BILLING_AND_INSURANCE 97.8/96.5 (231); QUALITY_AND_SAFETY 100/97.6 (167); CONSENT 96.3/95.2 (1466); INVESTIGATIONS 95.8/94.3 (504); SURGERY_AND_ANAESTHESIA 95.3/95.3 (489); ASSESSMENT 91.9/89.2 (37); EMERGENCY 85.9/83.1 (71); CLINICAL_NOTES 75.4/73.0 (126); OTHER 69.7/69.7 (132); MEDICOLEGAL 100/90.9 (22).

## CPU inference (ONNX Runtime, model A, 0.7 MB graph + 112 MB weights, 512x512 gray; t4 host under load average ~12)
ms/page including JPEG decode and resize: 1 thread 752, 2 threads 446, 4 threads 320, 8 threads 253. ONNX vs torch logits on 40 test pages: argmax agreement 40/40, max logit diff 0.09.

## Verification
- Calibration re-run from saved logits reproduces the reported JSON byte-for-byte.
- Split tests: no file in two splits, blind files only in test_blind, deterministic, stratified; label-mapping and threshold tie-handling tests pass.
- `modal app list`: nothing running at the end.

## Cost
Modal GPU (L4 list price USD 0.80/h): run A 7,667 s = USD 1.70; run B 9,606 s = USD 2.13; failed starts (missing package) under USD 0.05. GPU total about USD 3.9 of the USD 60 cap; CPU/memory share of the container is not metered here (estimate under USD 2).
