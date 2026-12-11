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

## Update 16:30: 26B-A4B LoRA (5,000 pages, 1 epoch) and E4B round 2 (14,000 pages)
ft 26B vs Sonnet/Opus (median CER, field acc): ALL 12.3%, 89.8% (Sonnet 3.5%, 95.2%); printed 5.0%, 96.6% (0.8%, 97.5%); handwritten 15.6%, 84.0% (Opus 3.4%, 92.8%); tables 29.2%, 92.1% (6.8%, 97.5%); outside reports 2.3%, 81.0% = Sonnet's 81.0% (1.0%, 81.0%); Kannada 20.6%, 82.9% (3.8%, 87.8%; E4B 74.5%).
ft 26B extraction vs Sonnet: lab test name+value F1 0.89/0.95; prescription patient 1.00/1.00, uhid 1.00/1.00, doctor 0.91/1.00, medicines 0.82/0.87; discharge patient 0.91/1.00, discharge date 1.00/0.92, diagnoses 0.87/0.87, medicines 0.92/0.96, admission date 0.69/0.92.
ft E4B round 2: ALL median CER 16.4%, field acc 86.0%; lab 0.90, prescription patient 0.95 / date 1.00, discharge patient 0.94 / dates 0.92, 0.83. Kannada still poor (little Kannada data).
Loops to token cap: 26B 9/200 pages, E4B 18-19/200.
Cost Modal A100 batched: 26B 0.0012 USD/page read (2,100 pages/h), 0.0007/doc extract; E4B 0.0010 and 0.0003. About 20-40x cheaper than Sonnet.
Page types MedGemma 26B can take NOW (pending a human spot check of the reference): extraction for identity fields (patient name, UHID) on prescriptions and discharge dates; reading of outside reports (field acc equal to Sonnet). Not yet: handwriting, tables, Kannada, reading printed forms (loops).
GPU spend so far about USD 95 (estimate from GPU-hours at list prices).

## Running now: 26B round 3 and E4B round 3 on 16,000 pages including Max-lane teacher pages (charts, handwriting, 375 Kannada pages); (older note follows)
E4B round 2 (14,000 pages), 26B-A4B LoRA (5,000 pages, 1 epoch). Entry point `MedGemmaFT` (engine "medgemma-ft") + router overrides + CLI flags committed; 68 tests pass.
