# R7-EVAL (13 Dec 2026, model ft/26b-r7, evaluated by Sonnet 5.5 claude-sonnet-5-5; constrained form_code, loop guard on)
## Classifier scorecard vs blind Opus truth, EHRC 200 (blind_rcr; 0 page/file overlap with r5/r6/r7 training = clean)
| engine | acc all | UNSURE | acc when answered | untitled 104: acc / UNSURE / acc-answered | title-rule 96 acc | blank recall / prec |
|---|---|---|---|---|---|---|
| pipeline (panel) | 95.0% | 0% | 95.0% | 96.2% / 0% / 96.2% | 93.8% | 6/11, 6/7 |
| r5 | 75.5% | 14.0% | 87.8% | 68.3% / 23.1% / 88.8% | 83.3% | 4/11, 4/7 |
| r6 | 60.0% | 28.0% | 83.3% | 43.3% / 47.1% / 81.8% | 78.1% | 5/11, 5/8 |
| r6+constrained | 70.5% | 19.0% | 87.0% | 51.9% / 35.6% / 80.6% | 90.6% | 6/11, 6/12 |
| **r7+constrained** | **83.0%** | 2.0% | **84.7%** | **75.0% / 2.9% / 77.2%** | 91.7% (92.6% answered) | **0/11, 0/1** |
EHBR: the 200 `blind_x` pages are NOT clean (70 are in the r7 training set, 144 in r6). Only 51 are clean (in no r5/r6/r7 set); images rendered to Modal r7x. r7 on those 51: 90.2% (46 title-rule 89.1%, 5 untitled 5/5), UNSURE 0%, blank recall 0/5; pipeline on the same 51: 88.2%. n is too small to promote on.
Agreement with OUR labels (all 200 EHBR, contaminated): r7 82.7% (r6c 76.8%, r5 72.4%); EHRC r7 91.4% (r6c 94.5%). Wrong-UHID when answered: EHRC r7 9.3% (r6c 8.5%), EHBR r7 16.7% (r6c 26.3%); UHID answered only 43/200 EHRC, 48/200 EHBR (use the linker; unchanged).
Failure modes (EHRC): truth-blank pages go to SEPARATOR_OR_NON_RECORD (6 of 11) or a form code; UNSURE is almost gone (2%), so errors are confident (not calibrated); ER_ASSESSMENT vs ER_INITIAL_ASSESSMENT 4, DISCHARGE_SUMMARY vs DISCHARGE_HANDOVER 3. 5/600 unparsed, 1 at token cap.
## Secondary
- kn100 (100 pages): median CER 30.7% as served, 25.2% with plain-prompt fallback on 8 empties (r6 36.3/33.3, r5 26.4); Kannada-char CER median 6.6% / 6.0% (r6 12.2%); 0 loops.
- OCR-200 (loop guard): mean/median CER 19.7/9.4%, field acc 90.8%, layout 76.1% (r6 20.5/11.3, 91.1, 77.6; v4 19.4/9.4, 90.4, 79.7; Sonnet 9.3/3.5, 95.2). 10 pages without transcription JSON. No page type within 1 pt of Sonnet/Opus.
- docs-api 79, discharge admission/discharge date (rule >=0.85): plain extraction 0.23/0.42, page_v1 0.22/0.12 (r6 plain 0.54/0.58; v4 0.54/0.83) -> FAIL, worse than r6. Lab name+value: plain 0.58, page_v1 0.81 (Sonnet 0.95, v4 0.91). Prescription date: plain 0.33, page_v1 0.92 (v4 1.00); doctor 0.86/0.82. Lab report_date page_v1 1.00.
## Promotion verdict (TRAINING-CYCLE rule: acc-when-answered >= panel, UNSURE <=20%, no >1 pt drop vs previous)
- Untitled pages (EHRC): NOT PROMOTED. 77.2% answered vs panel 96.2% (and r5 88.8%: r7 is -11.6 pt vs r5, -3.4 vs r6c).
- Title-rule pages (EHRC): NOT PROMOTED (92.6% vs panel 93.8%; +2 vs r6c).
- Blank detection: NOT PROMOTED, regression (0/11 vs panel 6/11, r6 5/11).
- EHBR: cannot be judged (51 clean pages; contaminated agreement 82.7% is only an our-label figure). Not promoted.
- Extraction (dates): FAIL. Previous version and the panel stay; no promotion, nothing to roll back. Best round so far on overall form accuracy (83.0% all) and UNSURE rate, worst on blank and calibration.
## R2 and files
- models/medgemma-mrd/7-26b/ (adapter 74,403,016 B, sha256 79b326cc3a424a47281b7f49d8166e5e805d9486bc7ddf38f1191cb440b03b8c + manifest.json), rclone check 0 differences, remote cat re-hash matches; models/registry.json entry 26b-r7 (production false). The merged model stays on the Modal volume ft/26b-r7.
- datasets/medgemma-mrd/r6/ and r7/ (train/val/sel jsonl, label files, images.json manifests by reference to gs://clinical-infra-mrd-drive-mirror/objects, *_extra.tar of non-GCS images, eval inputs, manifest.json SHA-256); rclone check rc 0 both. Not backed up: the 51-page clean-EHBR render (re-render with medgemma/mrd_render.py from r7/render_blindx.txt, id list in ~/rcr/medgemma/r7/).
- Outputs: ~/rcr/medgemma/r5/out_ft_26b_r7c.jsonl, out_ft_26b_r7cx.jsonl; results/MEDGEMMA-R7-2026-12-13.md; Modal volume r7x.
## Spend
A100 inference 2,328 GPU s measured (~USD 1.6 list) plus cold start and queue idle; estimate ~USD 3 of the remaining ~15 (list price, unverified). No training. Deployed app mrd-medgemma left deployed (scales to zero); nothing of mine running.
