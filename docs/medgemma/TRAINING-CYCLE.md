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
