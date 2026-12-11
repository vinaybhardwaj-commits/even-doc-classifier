# cls-pipeline-build report

Build commit 05f4a90 (183 passed). Served by Sonnet 5.5.

## Fix round 1 (refuter: Opus 5.5, REFUTE-1.md, tests from c9b98d5)
1. MAJOR fetch loss on resume: fetch now writes route_manifest.jsonl after downloads, listing only objects on disk. A failed download never reaches the router, so no `object_missing` row is cached; re-running retries it. Warning logged and counted in fetch info. Test: test_transient_fetch_failure_is_recovered_on_resume (was strict xfail, now passes).
2. MAJOR suite not hermetic: test_bedrock_claude_rules now stubs botocore.config as well.
3. Torn tail: JsonlWriter ends a torn last line with a newline before appending. Test passes.
4. report `labelled` counts only rows with a form_code; unresolved goes to `unlabelled`. Test passes.
5. panel_fallback needs >= 5 valid votes of 9, otherwise `unresolved`.
6. key uses --concurrency; key_sample trims to never exceed n.
7. Letterhead-shaped titles (<= 6 words naming hospital/company/web) skipped by novelty.
8. RealBackends.check_session (STS ARN ends /page-classifier) runs before panel/escalate/key.
9. fetch skips manifest rows whose sha256 is not 64-hex (counted as bad_sha).
Docs updated. Refuter tests committed as tests/test_cls_pipeline_oref.py with xfail markers removed.

Tests: 199 passed, 9 xfailed, 1 xpassed (the xfail/xpass are pre-existing, not pipeline). Before: 190 passed + 12 xfailed on the refuter's run.
Served by: Sonnet 5.5 (claude-sonnet-5-5).
