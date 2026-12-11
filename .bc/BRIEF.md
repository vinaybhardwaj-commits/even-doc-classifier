# Brief: medgemma-mrd-build (Sonnet builder, Max pool)
## Goal
Make MedGemma 2 on Modal a working reader/extractor for EHRC scans NOW, measured against Sonnet/Opus on the same benchmarks, so it can take over page types where it matches. Patient data on Modal is approved by Dr Bhardwaj. Modal workspace ale-83049 (CLI ~/modal-venv/bin/modal). GPU budget cap USD 150 for this lane; stop apps when idle.
## Known facts
- MedGemma 2 is served by another project as Modal app vr-medgemma2 (~/wt/vr-medgemma-modal-build/vr_medgemma2.py: google/medgemma-2-26B-A4B-it on vLLM; HF access via Modal secret ddi-hf). Do NOT touch that app or its key; build your own app `mrd-medgemma` with its own volume, reusing the pattern and the ddi-hf secret read-only. Variants: 26B-A4B-it and E4B (check exact HF ids).
- Benchmarks on this branch: results/OCR-BAKEOFF-2026-12-11.md (200 pages, scorer in the bake-off code, references under ~/rcr/bench) and results/DOCSAPI-BENCH-2026-12-11.md (extraction, 79 pages, Opus-on-image reference). Reuse their scorers unchanged.
- Teacher data arriving now: ~/rcr/rx/rx.jsonl from the backlog run (Sonnet/Opus transcriptions + fields, tiers 1-2, ~20k pages), page images under ~/rcr/rx/pages or ~/rcr/routed/pages.
## Steps
1. Zero-shot: run both MedGemma 2 variants on the 200 OCR pages and 79 extraction pages with the v2 combined prompt; score with the existing scorers; add rows to a new results/MEDGEMMA-2026-12-11.md (numbers only). Also record $/page on Modal at measured throughput (vLLM batching, L4/A10G/A100 as appropriate).
2. Fine-tune: LoRA on E4B (and 26B-A4B if it fits the budget) using teacher pages from rx.jsonl. Split by FILE; exclude every bench page and every page from a bench file. Start with ~5,000 pages, mixed by page type (charts, handwritten, printed forms, reports, Kannada). Train a same-size general vision model as a control (Gemma 4 E4B or Qwen2.5-VL-3B/7B) on the same data.
3. Evaluate fine-tuned models on the same benches; per page type table: CER, field accuracy, Kannada, row layout, $/page, pages/hour. Mark each page type where a fine-tuned model is within 1 point of Sonnet (or Opus for handwriting).
4. Package an inference entry point (Modal function) that the readextract router can call as engine "medgemma-ft", with the same output schema.
## Do not
Put PHI, images or weights in git (weights on the Modal volume). Exceed $150 GPU. Touch vr-medgemma2 or other projects' apps. Push.
Wait line: never block more than 4 minutes in one command; background long jobs and check every 3-4 minutes.
## Output
.bc/REPORT.md max 300 words: model that served you, commits, zero-shot and fine-tuned numbers vs Sonnet/Opus per page type, $/page, GPU spend, which page types MedGemma can take now. Touch .bc/medgemma-mrd-build.done
