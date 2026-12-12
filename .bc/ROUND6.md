# Round 6 plan (medgemma-mrd-build), written 12 Dec 2026 — NOT LAUNCHED, waiting for orchestrator go (not before Bedrock backlog ends ~20:15)

## 0. Findings that shape the plan
**Why 23,057 of 41,823 pages were assembled (not one bug; three causes, all verified on t4 + the Modal volume):**
1. `render_r5.log` says "rendered 41823 bad 0 of 41823": that was a *previous, larger render list*. The label join then wrote `sel.jsonl` with 23,057 pages. Today's pool is 92,113 form-labelled pages; 10,195 sit in the 913 excluded files; 81,918 eligible; 41,104 of those have a teacher transcription; 13,536 have fields+identity.
2. The cut is `build_r5.py` itself: CAP=150 pages per form code (+60 transcription pages) plus all pages with fields/blank/UNSURE. 74 form codes exceed the cap and **67,573 eligible pages are dropped by the cap**. A dry run on today's data (new teacher output has landed) selects 26,292, not 23,057, so the selection also drifts between runs (no frozen selection file).
3. `assemble_r5` silently skips selected pages that have no rendered image (`if not exists: continue`): **1,825 of the 23,057 selected pages (1,615 EHRC, 210 EHBR; 21 of them val) had no image**, so the trainer saw 20,929 page rows. The volume holds 47,497 images; 26,265 are not in the final selection (5,674 Kannada synthetic, ~20.6k left over from the 41,823 render).
**Fix:** one frozen `sel_r6.jsonl`; render *exactly* that list; assemble asserts `missing == 0` (fail loud, print the ids); raise the per-code cap (proposal: 600, rare codes all pages) so the set is ~45k page rows rather than 23k; log the funnel (pool -> eligible -> selected -> rendered -> assembled) into the manifest.
**Other build_r5 hazards to fix in the same pass:** (a) the teacher loop globs `teach/out_*.jsonl` in sorted name order and later files silently overwrite earlier reads of the same page: give an explicit precedence (Opus > Bedrock Sonnet > other Sonnet > rx) and store `label_source` per page; `out_bedrock_*` are already picked up by the glob (13,887 reads in out_bedrock_01..03 now, ~28k expected by 20:15); (b) re-assert at build time that no page from the bench / blind-key / kn100 / excluded files is selected (the bedrock files are new input); (c) "priority reads": I could not find a file by that name under ~/rcr or ~/rcr/teach — need the path from the orchestrator.

## 1. Data (build on t4, ~1 h, CPU)
- `build_r6.py` (from build_r5): frozen sel, cap 600/code, Bedrock + priority reads as transcription/fields/identity targets, per-page `label_source`, funnel report.
- Identity abstention targets (item 3): identity values become `null` *and are trained* (loss on, not masked) when the read is uncertain: (i) two independent reads of the page disagree on UHID/name (Bedrock Sonnet vs Opus/earlier read, where both exist), (ii) page-level identity disagrees with the linker's file-level identity, (iii) UHID/IP fails format. Everything else keeps its value. Today "missing label" = masked (not trained), so the model never learns to say null; r5 therefore invented UHIDs (blind key: wrong value on 7% EHRC / 18% EHBR pages, phantom UHID on 5 / 17 pages). Identity stays checked by the linker regardless; this only lowers the wrong-value rate.
- UNSURE form_code only for low-agreement labels (unchanged rule: `title_rule_v1.2_ambiguous`, `opus_vote`); issuer even/other/unknown with Altius=even (unchanged).

## 2. Training changes (item 5: keep Kannada gains, fix OCR)
Evidence on r5 vs v4 (200 pages): median CER 9.4 -> 14.7%, 7 pages at token cap (v4 3), 12 pages with no extractable transcription, outside-report median 1.2 -> 2.6%. Transcription is only on 61% of page rows (13,980 / 23,057), the answer is one long JSON (escaped newlines and quotes cost tokens; a truncated JSON loses everything), and the transcription tokens are a small share of the loss next to the many short JSON keys. Changes, in order of expected effect:
1. **Dual mode.** Keep the plain TRANSCRIBE prompt: add plain `read` rows (v4's 16k replay + every page that has a transcription) next to the page_v1 rows, so the plain-OCR behaviour of v4 is not overwritten. Cheapest and most likely to restore the 9.4%.
2. **Transcription loss weight x3** (per-segment weights in `train_lora.py`; currently a binary mask), transcription present on all selected rows where a read exists.
3. Page-mode `max_tokens` 8000 and a tolerant partial-JSON parse (recover form_code/identity/fields when only the tail of `transcription` is cut) so one long page does not zero the whole answer.
4. Kannada: keep the r5 Kannada mix unchanged (5,675 rows: real + synthetic + Mozhi + crops) and **gate on kn100: median Kannada CER <= 12.5%, loops <= 2**. Gated Nayana data is still blocked (HF access pending), so no new Kannada source.
5. Init from ft/26b-r5-s1100 or r5 final? Proposal: init from **26b-v4** (clean plain-OCR base) and train once on the new mix, not stack another round on r5. lr 7e-5, 1 epoch.
- **Run mechanics (lesson from r5):** the function timeout was 6 h and killed r5 at step ~1170/1663. Set timeout 23 h (Modal max 24 h), save optimizer state with the 100-step checkpoint so a resume is exact, `--detach`.
- Size and cost: ~45k page rows + 5.7k Kannada ≈ 51k rows ≈ 1.2 s/row on H100 ≈ 17 h ≈ USD 68 (list price, unverified) + evals ~USD 10. Round 6 is therefore ~USD 80; fits the USD 500 cap with margin (cumulative lane spend is not re-added from billing).

## 3. Step 0 (cheap, can run before the go if you approve ~USD 2): ablate the harness
Re-run r5 on the 200 OCR pages with max_tokens 8000 and partial-JSON recovery, keeping raw output. Tells us how much of 9.4 -> 14.7 and the 12 empty pages is the harness/token cap and how much is the model, before we pay for round 6.

## 4. Eval gates (item 4 and 5)
- `score_r5.py` fixed: form_code scored against **our pipeline labels** (`blind_keys_r5_OURS...`), reported as agreement on decided pages + UNSURE rate (the blind key has no form_code: current form_acc is 0.000 even for our own pipeline). Add identity buckets per field: right / empty (abstain) / WRONG / unparsed, and phantom ids; add parse-failure and token-cap counts. Wrong-value rate is the headline (wrong-patient focus), abstain rate second.
- Gates for r6 to be called better than r5: OCR median CER <= 9.4% (v4) and mean not above v4 (19.4%); kn100 median Kannada CER <= 12.5%, loops <= 2; blind-key identity WRONG rate down by at least half (EHRC UHID 8/116, EHBR UHID 14/78 today) with abstain, not omission, taking the difference; parse failures <= 1%; row layout >= 79.7%.
- Preserve to R2 as `6-26b/` with manifest, registry updated, model card updated.

## 5. Needed from the orchestrator before the go
1. Path/name of the "priority reads".
2. OK for step 0 (~USD 2) now, or skip.
3. Confirm 41,823 was meant as "every page with a read" (my reading; today ~41k eligible pages have a transcription), i.e. the larger set is wanted.
4. Confirm init from v4 (plan) rather than continuing r5.
Timeline once go is given after ~20:15: build+render ~2 h, train ~17 h, eval ~2 h.
