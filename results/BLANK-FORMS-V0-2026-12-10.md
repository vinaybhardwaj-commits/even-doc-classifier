# mrd-blankforms-build report
Model that served me: Sonnet 5.5 (global.anthropic.claude-sonnet-5-5). Branch blank-forms-v0.

**Goal A (built, model stage NOT run)**
- classifier/blank.py: pixel test (adaptive threshold, printed rules removed by morphology, header/footer/margins excluded; ink <0.35% = blank, >4% = filled, else unsure) plus Bedrock Sonnet 5.5 check for unsure pages (system text + cachePoint, nothing per-page in system, JSON {blank, struck_through}).
- classifier/blank_job.py: {sha256,page} -> render from the GCS mirror (injectable fetch, resumable, errors recorded). Never run against GCS.
- classifier/blank_eval.py; tests/test_blank.py: 7 pytest tests pass (local fake client and fake fetch).
- Eval on 200 pages (data/pages are single-page PDFs, not PNG). Gold blank = BLANK_OR_STRUCK_THROUGH or SEPARATOR_OR_NON_RECORD in gold2_opus (20 pages). Pixel stage alone: 3 blank, all correct (precision 1.00, recall 0.15); 87 filled (1 is a gold-blank page, misrouted); 109 unsure, so the model would be called on 109/200 (55%). Best-case recall after the model is 19/20.
- No AWS profile or config exists on this machine, so I did not run the model, did not check cacheReadInputTokens on calls 2-5, and have no model-stage precision/recall. Run `python classifier/blank_eval.py --model` where the bedrock profile exists. Session name page-blank-check is not set in code: put role_session_name in the profile.
- Weak spot: diagonal strike lines were not reliably detected by Hough (4 of about 14), so I left them out.

**Goal B (done)**: 8 rows added to form_catalogue.csv (pages=0, no counts): REFUSAL_OF_TREATMENT, AMBULANCE_MONITORING_CHECKLIST, CREDIT_NOTE, GIRTH_MONITORING_CHART, INVESTIGATION_LOG, EQUIPMENT_RENTAL_CHALLAN, OPERATIVE_NOTE_HANDWRITTEN, CROSS_CONSULT_REPLY. The existing family mapping in build_lexicon.py already covers them, so it needed no change. build_lexicon.py ran offline (counts hard-coded); l1/l2 CSVs regenerated. The L1 CSV also changed by 5 lines. The transfusion log is already covered by BLOOD_TRANSFUSION_MONITORING.

data/ was already in .gitignore. No patient data in commits.

## Fix round 1
1. Dropped `temperature` from the model call; test asserts it is absent.
2. INVESTIGATION_LOG family set to NURSING_CHARTS; lexicon rebuilt offline (INVOICE 8, PATIENT_CHART 21).
3. Added a long-diagonal-stroke detector (Hough on the page with printed rules removed; a stroke must be inked along at least 50% of its length). A heavily inked page with such a stroke goes to the model as "unsure". Pixel eval now: 3 blank (all correct), 74 filled (none gold-blank), 123 unsure (17 gold-blank). So 123/200 (62%) need the model, up from 109, and best-case recall is 20/20. 13 non-blank pages were newly routed to the model.
4. `page < 1` raises ValueError.
5. blank_job: last row per page wins; `load_last()` added.
Tests: 11 pass. Model stage still not run (no AWS profile here).

## Model stage, 10 Dec 2026 (run on the Mini, Bedrock Sonnet 5.5, ap-south-1)
Cache check before the run: calls 2-5 read 1,049 cached tokens and wrote 0.
200 answer-key pages, 20 gold blank or struck-through: tp 12, fp 2, fn 8, tn 178. Precision 0.86, recall 0.60. 109 model calls; 14 pages stayed unresolved after the model and count as not blank.
Next: send unresolved pages and pages the model calls struck-through-but-not-blank to Opus, and validate the pixel thresholds on held-out pages (thresholds were tuned on these 200).
