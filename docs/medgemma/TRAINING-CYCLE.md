# MedGemma-MRD training cycle (Dr Bhardwaj approved 13 Dec 2026). Binding for round 8 onward.
Role: page CLASSIFIER — replaces the 9-model panel on untitled pages + blank detection. Reading/extraction/identity stay with Sonnet/Opus; linker always validates identity.
Round 8+ target: classification only (form_code from the catalogue enum or UNSURE, blank, printed title). No transcription/extraction training.
Optimise, in order: (1) form accuracy on untitled pages vs blind Opus keys (accuracy-when-answered), (2) blank detection, (3) calibrated UNSURE, (4) cost/page.
Train only on trusted labels: title-rule pages; panel-unanimous or Opus-adjudicated pages; /review decisions (review/decisions/ in GCS); new-form examples on catalogue updates.
Never train on: blind EHRC 200, blind EHBR 200, kn100, and a 200-page blind sample per new hospital.
Cadence: shadow on every batch (log disagreements, no training); monthly continuation from last good version ($25-40); quarterly full retrain from base with data audit (~$80). Early trigger: >=2,000 new trusted labels, new hospital/form version, or weekly shadow disagreement >5%.
Promotion per page type: accuracy-when-answered >= panel on blind keys, UNSURE <=20%, no >1pt drop on any hospital/page type vs previous version; else previous stays. All versions in R2 models/medgemma-mrd/, rollback = registry change.
Budget: $50/round, $100/month.
Build next (after round 7 is scored): scripts for (a) shadow-mode logging in the batch pipeline, (b) trusted-label harvester from pipeline outputs + review decisions, (c) classifier-only training set + eval scorecard, (d) trigger check. Commit on this branch; independent Opus review before merge.

## Amendment 13 Dec (Dr Bhardwaj): the end goal is to replace Sonnet/Opus in the pipeline entirely. Two model tracks, not one.
Track C (classifier): as above — classification only from round 8; replaces the model panel.
Track R (reader): a separate MedGemma-MRD-Reader adapter for full text + extraction + identity reads, trained ONLY on Opus-quality labels (Opus transcriptions, Opus-adjudicated fields, /review corrections) — not on Sonnet output, which caps it at Sonnet's errors. Per page type, takes over from Sonnet/Opus under the same promotion rule (within 1 point of Sonnet on fields and character error; Opus for handwriting/Kannada), staged: printed → outside reports → tables → Kannada → handwriting. Every Opus read the pipeline still pays for becomes Track R training data, so the paid share shrinks each round.
Same cadence, budget per track, and blind-set rules. Track R round 1 starts after Track C round 8 is scored. Plan Track R data harvesting in item (b).

## Backup rule (13 Dec): after each round, (1) push code + docs/medgemma to GitHub (private), (2) adapter + manifest to R2 models/medgemma-mrd/<round>/, (3) the exact training/eval set for that round (jsonl + image manifest with SHA-256, plus the images if not already in gs://clinical-infra-mrd-drive-mirror/objects) to R2 datasets/medgemma-mrd/<round>/. Do (3) now for rounds 6 and 7 once round 7 eval finishes. Never put datasets in git.

## Adopted from docai-research-fc (13 Dec; report ~/oc/docai-research-fc/.bc/REPORT.md)
Track C: (1) UNSURE set by calibrated confidence: first-token label log-probs, calibrated on the blind holdout, threshold chosen per form-type group from the risk-coverage curve (replaces fixed thresholds). (2) Clean labels where C and the panel disagree via Opus/review before training. (3) Report per-script accuracy (English / Kannada / bilingual).
Track R (before round 1): (1) base-model bake-off on a frozen, Opus/review-corrected field-level gold set: current MedGemma LoRA vs Qwen3.6-35B-A3B, Chandra-OCR2, PaddleOCR-VL 1.6 — pick the base by evidence; (2) teacher-label denoising (second read + rule checks; disagreements to Opus); (3) constrained JSON with all keys present; (4) per-field confidence, low-confidence fields to review; (5) GRPO with per-field exact-match rewards only if SFT stays flat; (6) check MoE LoRA settings (router frozen, expert tensors targeted).
