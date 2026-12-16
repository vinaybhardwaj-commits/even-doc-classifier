# Brief: r11-handwriting-build (Builder, Sonnet 5.5, Bedrock). MedGemma round R11: handwriting. V asked 16 Dec how to close the gap (MedGemma handwritten median CER 18.0% r6 vs Opus ~1%).
Read ~/rcr/LEDGER.md and docs/medgemma/TRAINING-CYCLE.md first. Never redo anything listed. Do not edit medgemma/cycle/exclusion.py (r8 lane owns it); use it on every row.
Diagnosis to act on:
1. Labels: earlier rounds learned handwriting mostly from Sonnet reads, which misread handwriting. Today Opus 5.5 is reading ~25,700 handwritten/Kannada pages (~/rcr/teach/out_bedrock_opus_ehbr_*.jsonl done; out_bedrock_opus_ehrc_*.jsonl finishing ~16:00 IST). Train handwriting ONLY on Opus reads (or Opus+Sonnet agreement). Never re-read pages.
2. Resolution: full pages are downscaled before the image encoder, which erases pen strokes. Build a tiling path: split each page into overlapping horizontal bands at native scan resolution (target the encoder's input size, e.g. 896 px), align each band to its slice of the Opus transcription (use line/word order; drop bands you cannot align confidently), train and infer per band, then stitch.
3. Vocabulary: drug names and lab tests dominate handwriting errors. Add a post-correction step that snaps tokens to the Even DDI drug table (~/ddi702-packs/*.ddipack via the DDI API on t4) and CDMSS lab names, only when edit distance is small and the snapped term fits the field; log every change.
4. Confidence: emit per-line confidence; lines below threshold go to Opus. Measure what share of handwritten lines MedGemma can keep at Opus-level accuracy.
Step A now (no waiting): base-model bake-off on 150 handwritten pages from the EHBR Opus reads (held out by file): MedGemma r7 full-page vs MedGemma r7 tiled vs Qwen3.6-35B-A3B, Chandra-OCR2, PaddleOCR-VL 1.6 (Modal, inference only, cap USD 25). Report CER per model, full vs tiled.
Step B: build the R11 training set (handwritten pages, tiled, Opus targets), hold out 10% by file as hw-own-holdout. Train after the EHRC Opus reads finish, starting from the best base in Step A (adapter on MedGemma r7 unless another base wins by >3 CER points; if so, stop and report before training), deploy + Function.spawn, cap USD 60.
Score: handwritten CER on OCR-200 handwritten subset and hw-own-holdout, with and without vocabulary snap; share of lines kept at confidence >= threshold with CER <= 3%; form-type check on the EHRC blind key (no drop > 1 point vs r7). Save weights + dataset to R2 (models/medgemma-mrd/11-26b, datasets/medgemma-mrd/11/).
Output: commit on r11-handwriting-build; report under 300 words to .bc/REPORT.md (model that served you, bake-off table, scores, spend); touch .bc/r11-handwriting-build.done.

## Addendum (orchestrator, 16 Dec 08:50): V wants a dedicated open-source reader in the stack if one beats MedGemma, so MedGemma can stay the classifier.
Widen Step A. Models (open weights only, run on our own Modal; pages never leave our infra):
- MedGemma r7 full page and tiled (baseline)
- Qwen3.5-27B and Qwen3.5-122B (top open-weight handwriting scores on socOCRbench, Dec 2026: HW text 0.583 and 0.589; Qwen3.5-397B 0.614 if it fits within budget, else skip)
- Qwen3.6-35B-A3B
- Chandra OCR 2 (open-weight; check and record its licence terms for commercial use in the report)
- dots.mocr
- PaddleOCR-VL 1.6
Same 150 held-out handwritten EHBR pages, Opus reads as reference; also run 50 Kannada pages from the same pool. Report CER handwritten, CER Kannada, field accuracy on drug names, pages/hour per GPU and USD per 1,000 pages. Budget for Step A raised to USD 60.
Then STOP and report before Step B. The orchestrator decides: if an open reader beats MedGemma by >3 CER points, Step B fine-tunes that model as the reader (Track R) on Opus labels, and MedGemma stays the classifier.

## Addendum 2 (orchestrator, 16 Dec 09:00): where each model runs
- Bedrock (no GPU needed; boto3 profile bedrock, AWS_CONFIG_FILE=~/rcr/aws_config; verified callable 16 Dec in ap-south-1, us-east-1, us-west-2): qwen.qwen3-vl-235b-a22b (socOCRbench HW text 0.563), moonshotai.kimi-k2.5, mistral.mistral-large-3-675b-instruct, google.gemma-3-27b-it. Add all four to Step A. Prefer ap-south-1.
- Not on Bedrock (Qwen3.5 27B/122B/397B, Chandra OCR 2, dots.mocr, PaddleOCR-VL, MedGemma): run open weights from Hugging Face in our own Modal containers (vLLM where supported), inference only, within the USD 60 Step A cap.
Record for each model: where it ran, USD per 1,000 pages, pages/hour.
