# medgemma-mrd-build: INTERIM (first checkpoint), 11 Dec 2026
Served by: Sonnet 5.5 (claude-sonnet-5-5).
Commits: 6586e44, c396a2d + later on branch medgemma-mrd-build. Numbers: results/MEDGEMMA-2026-12-11.md. Not pushed.
Modal app `mrd-medgemma` (volumes mrd-medgemma-weights/-data); vr-medgemma2 untouched.

## First fine-tuned checkpoint: MedGemma 2 E4B LoRA (5,000 pages, 2 epochs, split by file, 0 bench-file overlap)
OCR, 200 pages (Sonnet / Opus / zero-shot E4B / ft E4B): median CER 3.5 / 1.1 / 30.3 / 16.2%; field acc 95.2 / 95.5 / 70.3 / 84.8%.
Per type, ft E4B vs reference (median CER, field acc): printed 7.9%, 94.1% (Sonnet 0.8%, 97.5%); handwritten 15.3%, 79.3% (Opus 3.4%, 92.8%); tables 33.8%, 85.9% (Sonnet 6.8%, 97.5%); outside reports 2.2%, 76.2% (Sonnet 1.0%, 81.0%); Kannada 74.5%, 70.7% (Sonnet 3.8%, 87.8%).
Extraction vs Opus-on-image (ft E4B / Sonnet): lab test name+value F1 0.85/0.95; prescription patient 0.95/1.00, date 1.00/0.92, medicines 0.73/0.87; discharge patient 0.89/1.00, dates 0.38-0.50/0.92 (weak).
Main defect: 9.5% of pages loop to the token cap (mean CER blown up; clipped-at-100% CER 27.7% vs Sonnet 9.3%). Repetition penalty 1.05 did not fix it.
Control (Gemma 4 E4B, same data): clearly worse (median CER 19%, field acc 70%, extraction patient 0.68-0.91).
Cost on Modal A100 batched: about USD 0.001/page read (2,500 pages/h), 0.0004/doc extract (7,000/h); Sonnet 0.021, Opus 0.036.
**No page type is within 1 point of Sonnet/Opus yet.** Closest: prescription extraction, outside-report reading.

## Running now
E4B round 2 (14,000 pages), 26B-A4B LoRA (5,000 pages, 1 epoch). Entry point `MedGemmaFT` (engine "medgemma-ft") + router overrides + CLI flags committed; 68 tests pass.
