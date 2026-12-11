# MedGemma-MRD adapters (EHRC scan reader/extractor)
LoRA adapters (r=16, alpha=32, dropout 0.05; language-model q/k/v/o/gate/up/down) on google/medgemma-2-E4B-it, google/medgemma-2-26B-A4B-it and a general vision control (google/gemma-4-E4B-it). Weights live on R2 (`box:tailnet-box/models/medgemma-mrd/<round>-<variant>/`), never in git. `registry.json` maps version -> R2 path + sha256 + OCR scores; `load_adapter.py <version> <dir>` pulls and verifies.

| version | base | data | epochs |
|---|---|---|---|
| e4b-v1 / 26b-v1 / ctl-v1 | E4B / 26B-A4B / gemma-4 E4B control | v1: 5,000 read pages (+ extraction examples) | 2 / 1 / 2 |
| e4b-v2 | E4B | v2: 14,000 pages | 1 |
| e4b-v3, 26b-v3 | E4B, 26B | v3: 16,000 pages incl. Max-lane charts/handwriting/Kannada | 1 |
(26b-v2 failed in training and was not preserved.)

## Training data and licences
EHRC/EHBR scanned records with Opus/Sonnet teacher transcriptions and fields (Even-internal patient data, approved by Dr Bhardwaj; stays on t4/Modal/R2; split by source file, every bench file excluded). Round 4+ adds synthetic Kannada: kn Wikipedia (CC BY-SA 4.0), Karya transcripts and blogs (Even-internal), KannadaLit4NLP (CC BY 4.0, Basavanna C, Manjunath S, Guru D.S., Data in Brief 67 (2026) 112983), Nayana OCR corpus 2025 Kannada (CC BY-NC-4.0; used on owner's instruction 11 Dec 2026; commercial-use permission from Cognitive Lab pending), Mozhi (darknight054/indic-mozhi-ocr; licence unstated; used on owner's instruction 11 Dec 2026). Eval-only, never trained: sarvamai/indic-ocr-bench kn, meharuhanzz/OCR-Bench1000-Kannada.

## Use / limits
OCR reading and field extraction of scanned hospital pages via engine `medgemma-ft`. As of round 3 no page type is within 1 point of Sonnet (Opus for handwriting) on CER; Kannada and tables are weakest; repetition loops are trimmed/retried by `medgemma/loopguard.py`. Check `registry.json` scores before routing a page type to a version. Wrong-patient risk: identity fields must stay cross-checked as in the router.
