# READ / EXTRACT v2 output schemas

Package `classifier/readextract/`. Output JSONL has three record kinds: `read` (per page), `extract` (per document), `error` (ignored on resume).
Join page to document with `doc_id` (the `read` record) / `page_ids` (the `extract` record).

## Engines and routing
| stage | when | engine |
|---|---|---|
| READ | handwritten or Kannada/bilingual page | Opus 5.5 |
| READ | everything else, and unknown | Sonnet 5.5 |
| READ | BLANK, RADIOLOGY_IMAGE, CLINICAL_PHOTO | not read |
| EXTRACT | LAB_REPORT | Gemini 3.5 Flash on image; Sonnet 5.5 if a required field is empty, Flash failed, or Flash identity disagrees with the READ transcription |
| EXTRACT | DISCHARGE_SUMMARY, PRESCRIPTION, CLINICAL_NOTES, RADIOLOGY_REPORT, DIAGNOSTIC_REPORT | Sonnet 5.5 on image |
| EXTRACT | any other class | Sonnet 5.5, identity block only |
| EXTRACT | BLANK, RADIOLOGY_IMAGE, CLINICAL_PHOTO, BANK_DOCUMENT, TC_DOCS, NON_MEDICAL | not extracted |

Handwriting/Kannada flag order: page-record fields, label hint (`HANDWRITTEN` in the form code), Gemini Flash yes/no (`--flags auto`). A failed detection is "unknown" and goes to Sonnet. Extraction never reads OCR text; the READ text is used only for the Flash identity consistency check.

## `extract` record
```
{"kind":"extract","doc_id","cls","page_ids":[..],"engine":"sonnet","escalated":false,"escalation_reasons":[],
 "calls":[{"engine","role":"primary|escalation|primary_failed|escalation_failed","cost_usd","in_tok","out_tok"}],
 "cost_usd":0.011,"confidence":0.7,
 "identity":{"uhid":{"value","engine","confidence"}, ...}, "fields":{ "<field>":{"value","engine","confidence"} }}
```
Confidence is a heuristic, not a calibrated probability: 0 empty field, 0.7 one engine, 1.0 two engines agree (escalation case). Document confidence is the mean over the class's required fields. READ confidence is `1 - share of [illegible] words` (0 when empty).

## Identity block (every extracted class)
`uhid, ip_number, patient_name, age_sex, hospital, document_date` (date as YYYY-MM-DD or null). `document_date` and the class date (`report_date`, `prescription_date`, `note_date`) fill each other when only one was read. There was no existing identity schema module in `classifier/`; this block is new and follows the names in the Docs API bench.

## Class fields and mapping to Even docclassify
| class | fields | Even docclassify name |
|---|---|---|
| LAB_REPORT | `report_date`, `tests[{param_name,param_value,unit}]` | lab extractor `param_name`/`param_value` (openai_functions); `patient_name`, `uhid` in identity |
| DISCHARGE_SUMMARY | `admission_date, discharge_date, diagnoses[], procedure_types[], medicines[], tests_prescribed_post_discharge[], followup_date, diet_advice, discharge_advice` | Go `ExtractedSummary` json tags (same names). `previous_medical_history_*` and `planned_procedure` are not extracted (not in the benchmark) |
| PRESCRIPTION | `doctor_name, prescription_date, diagnosis[], symptoms[], medicines[], tests[]` | prescription extractor list in the bench (`tests` = Even's `tests`; the vision prompt calls it `tests_advised`) |
| CLINICAL_NOTES | `note_date, doctor_name, diagnosis[], symptoms[], medicines[], plan` | **no Even equivalent found; proposed** (INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES has no extractor in the copied tree) |
| RADIOLOGY_REPORT, DIAGNOSTIC_REPORT | `modality, body_part, impression, report_date, reporting_doctor` | **proposed**; the Go radiology/diagnostic schemas were not in the copied tree |

The Even prescription and discharge schemas the bench used were themselves reconstructed (the `docclassifypb` protos were not in the tree), so the mapping must be re-checked against the real protos before Pulse consumes it.
