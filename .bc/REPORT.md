# bioartefact-e2e-build report
**Served by:** Sonnet 5.5 (claude-sonnet-5-5).
**Commits (not pushed):** merge cls-pipeline-build; contract + hospital-aware title map; 338f302 readers; 236c0cf identity/resolve/sheet/report/compare; 1632f70 CLI/orchestrator/ingest/classify/novelty/student gate; 416ff7f duplicates + folder hints (Addendum 1-2,5); 9e2a78e catalogue learning + learning log (3-4); resolve adapter fix.
**Command:** `python -m classifier.run --source --hospital {EHRC,EHBR,EHIN} --out --max-usd N --readers max-lanes,modal-ft,bedrock --stages ...`
**Stages:** ingest, route, classify (title rule, optional student gate off by default, panel, escalate, assemble), novelty, read (max-lanes, modal-ft slots, bedrock last, off unless named), identity, resolve (resolver subprocess), sheet (Pages/Patients/Unlinked/Method), report. Resumable; --force reruns.
**Rehearsal:** 300 EHRC files / 2,379 pages, bench files excluded. Classification run fresh (Gemini titles, 7-model panel, Sonnet+Opus on the 120 lowest-agreement pages only). Bedrock readers off. 39 tests pass in tests/run.
- Classification agreement with v5: **96.43%** (85 of 2,379 differ). By our decision path: title_rule 6/1854, panel_cheap 2/259, panel_full 3/20, opus_vote 15/100, panel_fallback 59/146. The 146 fallback pages are the 146 low-agreement pages I did not escalate to stay under the cap, so most of the gap is cap-driven.
- Linking: both linked 1,326 pages, 100% same UHID. 997 pages linked in v5 are unlinked here: resolver offline, no adjudication or issuer re-read, one registry individual per UHID row.
- Reads: 20 pages from Max lanes (teacher output exists only for bench files, excluded); 2,266 pending; 93 not readable.
**Spend:** not metered by the pipeline (title and panel stages have no meter). Estimated well under USD 10; no Bedrock readers run.
**Open gaps:** resolver and student branches unmerged (resolver run from a git archive; student onnx predictor untested); resolver has no folder-hint flag; Gemini confirmer for catalogue learning is injected, not built in; modal-ft is a placeholder; registry individuals not merged across UHIDs; panel stages need a spend meter; vendor = second path segment.

## Fix round 1 (refuter FAIL: 1 blocker, 6 major)
- **Blocker:** files.jsonl `batch` is now the case folder; `vendor` is a separate field (50 files: 47 batches, 3 vendors).
- `--reviewed-defaults` always passed to the resolver.
- PHI: two real identifiers replaced by synthetic values in code and tests. Unpushed history rewritten (filter-branch); the old objects and backup ref were pruned and a search of every commit finds none of the old values.
- Catalogue versions default to `<out>/catalogue`; reaching `taxonomy/versions` needs `--promote-catalogue DEST`.
- One run ledger (`ledger.jsonl`): classify titles/panel/escalate are estimated and capped, novelty/read/identity start from what is left.
- A rerun reclassifies pages on an older catalogue version.
- A Gemini confirmer is built when `--novelty-proposals` is set; without one, no Opus call is made.
- Tests: 85 pass (tests/run plus test_pipeline_core; the three refuter xfails fixed, 4 other strict xfails removed). `test_pipeline.py` renamed `test_pipeline_core.py`.
- **Mini rehearsal** (50 files, 425 pages, `--max-usd 3`): all stages ran; ledger estimated USD 2.99; escalation capped, so 13 pages are `panel_fallback`. Estimates exclude retries, so real spend may be somewhat higher.

## Fix round 2 (refuter: 0 blocker, 1 major)
- **Major:** the ledger now books each estimated paid call in `Gate.take()` before the call (reserve-before-call, as in readextract v2.1), so a kill mid-titles/panel/escalate keeps every call on `ledger.jsonl`. Refuter test `test_kill_mid_classify_keeps_spend_on_the_ledger` passes with its xfail marker removed; added a per-call booking test.
- **Minor:** identity extract is charged before the paid subprocess starts. Files loose in a vendor folder get `batch=""` (the resolver then gives them no folder siblings); test added.
- Tests: 88 pass (tests/run plus test_pipeline_core).
- **Not done, needs Vinay's OK:** deleting the refuter's old branch `bioartefact-e2e-oref-tests` (pre-rewrite history, still holds the two scrubbed identifiers), then reflog expire and gc.
