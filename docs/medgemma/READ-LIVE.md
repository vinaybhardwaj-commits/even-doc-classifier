# MedGemma reader live in the READ stage (routing/mrd-live.yaml)

Default behaviour is unchanged. `python -m classifier.run.batch --batch <id> --routing routing/mrd-live.yaml` turns on: Classifier 10 (as c10-live.yaml) + the MedGemma reader. No Sonnet anywhere.

- **Reader**: `classifier/run/mreader.py`, called from `read_stage.medgemma_read`. Deployed Modal app `mrd-medgemma` (mrd-* only, <= 8 containers), adapter key `ft/26b-<medgemma.read.adapter>` (default `readerA`).
  **Reader B = change `medgemma.read.adapter` to `readerB`** (key and `routing/mrd-read-thresholds-readerB.json` follow; a thresholds file fitted for another adapter is refused, so refit first).
- **Confidence** = exp(mean token log-prob) of the page. **Runaway** = `medgemma/loopguard.runaway` on the returned text (server `loop_guard` retries a looping page once; `too_long` is only judged when a real expected length is given). The deployed app predates `runaway_guard`, so the flag is computed client side.
- **UNSURE** = below the page type's cut (`routing/mrd-read-thresholds-<adapter>.json`, page types printed_filled / outside_reports / tables / handwritten / kannada / poor_scans), runaway, empty text, backend error, timeout.
- **Opus** gets UNSURE pages only, image-only request (the transcription prompt + the page image; no MedGemma or pipeline text), lowest confidence first, at most floor(5% of the run's pages). Output is accepted only if non-empty (and fields JSON parses when requested), else `opus_unsure`.
  Pages past the cap / failed Opus keep MedGemma's text as `medgemma_r_lowconf` (`read_lowconf`); a page with no MedGemma text at all stays in `read/pending.jsonl` with its reason.
- **Output per page** (reads.jsonl): `read_backend` (medgemma_r | opus | medgemma_r_lowconf), `medgemma_conf`, `read_fallback_reason`, `decided_by`, `page_type`. Run summary (`read/summary.json` -> `medgemma_reader`, and `counts.backends.read.medgemma_reader`): routing version + digest, thresholds digest, counts per backend and page type, Opus share, Opus USD, Modal batches / GPU seconds.
- The Sonnet `bedrock` reader is refused when this routing is on. Reader A returns text only, so no extract records are created from it (no empty extracts).

## Proof (OCR-200, Reader A stand-in, 95 / 5 point, thresholds fitted on one stratified half, scored on the other, both folds)
Pooled held-out, CER vs the Sonnet+Opus consensus reference (mean / median): see `.bc/REPORT.md` for the table; headline: MedGemma-only 15.3% / 7.2% -> cascade 15.0% / 7.3%; Opus share 5.0% (10 of 200 pages), UNSURE 9.5%;
Modal about USD 1.58 and Bedrock about USD 0.99 per 1,000 pages. Opus pages are the hardest ones, and Opus itself differs from the consensus reference by about 10.6% mean CER on this set (it is half of that reference), so the cascade gain is small here.
