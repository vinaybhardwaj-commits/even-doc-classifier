# integrate-v14-build report
Model: Sonnet 5.5 (claude-sonnet-5-5).
Merged catalogue-v14-build into pipeline-main. One conflict, classifier/title_map.py: kept both. The pipeline's per-form `hospitals` filter stays. v1.4's `hospital_title_variants` apply only when hospital matches. The pipeline already passes ctx.hospital (--hospital) into load_title_map, so that option picks the variants. form_catalogue.csv (v1.3.1) untouched (sha test passes).
Tests: 763 passed, 2 failed, 9 xfailed, 1 xpassed. The two failures (readextract test_real_stored_run, test_resolver_missing) fail identically on the pre-merge commit. Two files (test_bench_docsapi, test_ocr_bakeoff) can't be collected here (no rapidfuzz), so they were skipped. New test: test_ehbr_only_variants_never_fire_for_ehrc.
Replay: EHRC map v1.4 vs v1.3.1, 833 titles (catalogue + EHBR decision titles): 0 changes, JSON identical. I did not replay stored RCR/Shwetha page data, only title-rule lookups.
No push.
