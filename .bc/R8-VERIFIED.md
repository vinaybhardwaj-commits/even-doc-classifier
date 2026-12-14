# Lane brief: verified labels -> P1 backlog check -> round 8 (t4). Builder = Sonnet 5.5 (claude-sonnet-5-5); refuter = separate Opus 5.5 lane (claude-opus-5-5).
Branch: verified-labels (based on medgemma-mrd-build 04637ad). Plan: docs/medgemma/ROUND-PLAN.md. Code: medgemma/cycle/verify.py (+ tests/test_verify.py, 42 cycle tests pass).
When waiting for a long job, never block for more than 4 minutes in one command. Run long jobs in the background and check on them every 3-4 minutes with a short command.

Goal: train MedGemma only on labels an independent source confirms, measure where those labels beat Sonnet/Opus, run P1 and round 8, promote what passes.
Known facts: data under ~/rcr (pipeline labels final_labels.jsonl, segment output, blank_run outputs, r6 rendered images on the Modal volume, Max-lane Opus reads ~/rcr/teach/out_NN.jsonl, Bedrock Sonnet reads). Review decisions: GCS review/decisions/ in clinical-infra. KX/db13 exports: the --cohort-dir files the pipeline uses (kx registrations + kx_ip_admissions + kx_discharge_summar*). Even DDI drug names: even-ddi-kb; CDMSS lab definitions: CDMSS lab corpus. Exclusion list: python -m cycle.exclusion build (1,469 pages / 1,304 files + EHBR blind v2). Scans in Drive from Kotresh and Swetha (EHRC 63,581 pages, EHBR ~24,400) are the real-page pool.

Steps
1. Budget gate first: total December Modal spend so far. If spend + $50 > $100, STOP before any GPU job and report the figure.
2. Inputs: locate the files above; write their paths and row counts to .bc/R8-INPUTS.md. If any is missing, run without it and say so.
3. Verified form labels: python -m cycle.verify form --pipeline <all pipeline outputs> --review <decisions export> --segments <segment output> --ink <ink.jsonl> --blank-runs <votes> --out ~/rcr/medgemma/r8/verified_form.jsonl. Compute ink.jsonl first with verify.ink_fraction over rendered images of blank-voted pages.
4. Verified read labels: python -m cycle.verify read --reads <Opus + Sonnet reads> --kx-registrations .. --kx-admissions .. --ddi .. --labs .. --out ~/rcr/medgemma/r8/verified_read.jsonl.
5. Measure on the fixed keys (EHRC 200, EHBR v2 200 when labelled): verify.compare_to_key against the Opus key, the panel and Sonnet, per job, source, hospital and page type. Pages of the keys are measured only, never trained.
6. P1 (no training): run the best existing adapters (6-26b reader, 7-26b forms) over every backlog page type Sonnet/Opus already read; score against the verified labels per hospital and page type; mark each type pass/fail on the rule in ROUND-PLAN.md. Cap GPU at $10.
7. Round 8: verify mask -> title-masked copies; verify.cls_set -> train/val; check images exist (mrd_synth build_cls); spawn_train.py (deployed app) from the round-7 init; score with cycle.scorecard on the fixed keys vs the panel and round 7. Cap $50.
8. Refuter lane (Opus, separate) reviews the diff of any code change and reruns tests/test_verify.py + cycle tests before training starts.
9. Preserve: adapter to R2 models/medgemma-mrd/8-26b, dataset manifest to R2 datasets/medgemma-mrd/r8; push code to the branch.

Do not: write to even-prod, redeploy live services, train on teacher-only labels, touch the exclusion list except to add, exceed the caps.
Output: .bc/R8-REPORT.md (counts per job and source, verified-vs-teacher disagreement table, P1 pass/fail per page type, round 8 scorecard, spend). Report back under 150 words. Write .bc/R8-VERIFIED.done when finished. Report the model that served you.
