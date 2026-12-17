# Labelling brief: EHBR blind set v2 (200 pages), for an Opus lane on Max/Bedrock (run later, not in this lane)
Purpose: a clean, blind answer key for classifier accuracy (replaces the leaked blind_x set). Truth must not come from, or be shown, any pipeline / panel / MedGemma output.
Inputs (all under ~/rcr/medgemma/exclusion/, not in git): ehbr_blind_v2_order.json (opaque id q001..q200 -> page id, shuffled; give the lane ONLY the q-ids and rendered images), ehbr_blind_v2_pages.txt (the 200 page ids), ehbr_blind_v2_strata.json (sampling counts).
Render each page with medgemma/mrd_render.py (same as the other blind sets, images named q###.jpg so the lane never sees a hash, file or hospital).
Lane rules:
1. One Opus call per page, image only. Prompt = the closed catalogue list (taxonomy/form_catalogue.csv form_code values) + "Return JSON {form_code, blank, title_text, script, confidence}"; form_code must be one catalogue code, UNSURE only if truly undecidable; blank = unfilled form / empty / separator / struck through; title_text = printed title as written or null; script = english|kannada|bilingual.
2. Two independent Opus passes (different page order); agreement = key. Disagreements and any UNSURE go to a third adjudication pass with both answers shown (still no pipeline labels). Anything still undecided -> flagged for Dr Bhardwaj / review queue, NOT guessed; keep it out of scoring.
3. Never read pipeline_form_code, decided_by, final_labels.jsonl, panel outputs or any r5/r6/r7 files for these pages.
4. Output: ~/rcr/medgemma/exclusion/ehbr_blind_v2_key.jsonl rows {q, form_code, blank, title_text, script, passes, adjudicated}; report counts only (agreement rate, adjudicated, undecided). No page text / identifiers in any bus message.
5. After keys exist: add them to student/data/manifest.jsonl style truth (blind_truth) for cycle.scorecard, keep the page list in the exclusion list (already included), and never train on any of these pages or their files.
