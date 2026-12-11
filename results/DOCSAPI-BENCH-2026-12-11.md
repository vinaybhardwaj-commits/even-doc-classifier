# Docs API / docclassify benchmark on EHRC pages, 11 Dec 2026

Even stack = monorepo commit fac9807c59 (read-only copy at ~/docsapi_src, nothing copied into git). Pages and outputs are PHI and stay under ~/rcr/bench.

## What ran and what did not

- **Docs API OCR (Document AI, us): NOT run.** clinical-infra has no Document AI processor in `us` (list_processors returns none) and creating one was not authorised. On PNG pages FITZ has no text layer, so EVEN_PROD OCR = Document AI only. The ocr-bakeoff lane reached the same finding. No text was saved to ~/rcr/bench/docsapi_text/.
- **Substitute OCR text**: Gemini 3.5 Flash transcription (Vertex), 2.84 USD per 1000 pages at assumed list prices, 3.4 s/page. Every number below for Even's text-based models is therefore 'Even's model on good OCR text'; real Document AI text could score lower.
- **/classify_doc pickle**: loads and runs locally, but only on Python 3.11 + dill 0.3.7 + scikit-learn 1.4.1.post1 (numpy 1.26.4). On Python 3.10 it fails: `ModuleNotFoundError: __builtin__` without dill, then `SystemError: unknown opcode` inside the dill-pickled `pre_process_text` (bytecode from a 3.11 interpreter). Pipeline = preprocess -> TF-IDF -> logistic regression, 9 classes. Endpoint rule: under 20 words -> HTTP 400 (counted as rejected).
- **Go ClassifyDoc LLM path** (feature flag LLM_FOR_CLASSIFY_DOCUMENT): prompt read from the Go source; model openai DefaultMiniModel **substituted by Gemini 3.5 Flash**.
- **Extraction**: Even Python `/extract_metadata` and `/extract_multiple_digital_values` prompts run with Gemini 3.5 Flash in place of gpt-4o-mini. The Go proto schemas (docclassifypb) are not in the copied tree, so discharge/prescription schemas use the Go `ExtractedSummary` field list and a plausible prescription field list. The Go prescription vision prompt (gemini-3.5-flash) ran as is, minus booked items.
- Not covered: /extract (invoice), invoice extractors, radiology and diagnostic extractors, /similar_images (needs Qdrant), fraud/handwriting inspector (extract_doc_metadata.go: a quality and AI-fake screen, not a field extractor).

## Test set

400 pages: 200 blind-key pages (truth = Opus blind key) + 200 more drawn to equalise our L1 classes (truth = our final label; key agrees with our final label on 190/200 at form level, 192/200 at L1). The set is class-balanced, not natural-frequency, so the overall accuracy figures below are not what production would see.

## 1. Classification vs our L1

Class mapping Even -> our L1: BIRTH_CERTIFICATE, IMMUN_CERTIFICATE -> CERTIFICATE; LAB_REPORT, PRESCRIPTION, INVOICE, DISCHARGE_SUMMARY, RADIOLOGY_REPORT, DIAGNOSTIC_REPORT -> same; INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES -> CLINICAL_NOTES; OTHER (LLM path only) -> OTHER.
**Our L1 classes with no Even class (accuracy structurally 0, apart from OTHER on the LLM path):** CONSENT_FORM, ADMIN_RECORD, PATIENT_CHART, PROCEDURE_RECORD, IDENTITY_DOCUMENT, IMPLANT_RECORD, MEDICOLEGAL, CLAIM_FORM, BLANK, RADIOLOGY_IMAGE, CLINICAL_PHOTO, BANK_DOCUMENT, TC_DOCS, NON_MEDICAL, MULTIPLE. The pickle has no OTHER, so it forces every such page into one of 9 classes.

| Metric | Docs API pickle | Go LLM (Gemini sub) |
|---|---|---|
| Overall (400 pages) | 0.285 | 0.400 |
| On classes Even has a bucket for (189 pages) | 0.603 | 0.847 |
| Blind-key pages only (200) | 0.270 | 0.365 |
| Rejected (<20 words) / parse errors | 13 / 0 | 0 / 1 |
| Cost per page (classifier call only) | ~0 (CPU) | 0.37 USD per 1000 |
| Latency per page | <10 ms | 0.9 s |
| Our classifier on the 200 key pages (final label vs key, L1) | 0.960 | |

Per our L1 class (accuracy, n):

| L1 class | n | pickle | Go LLM |
|---|---|---|---|
| ADMIN_RECORD | 28 | 0.00 | 0.00 |
| BLANK | 22 | 0.00 | 0.00 |
| CLAIM_FORM | 3 | 0.00 | 0.00 |
| CLINICAL_NOTES | 22 | 0.09 | 0.59 |
| CONSENT_FORM | 46 | 0.00 | 0.00 |
| DIAGNOSTIC_REPORT | 22 | 0.95 | 0.91 |
| DISCHARGE_SUMMARY | 35 | 0.91 | 0.89 |
| IDENTITY_DOCUMENT | 22 | 0.00 | 0.00 |
| IMPLANT_RECORD | 22 | 0.00 | 0.00 |
| INVOICE | 22 | 0.73 | 0.82 |
| LAB_REPORT | 22 | 0.41 | 1.00 |
| MEDICOLEGAL | 22 | 0.00 | 0.00 |
| OTHER | 22 | 0.00 | 0.59 |
| PATIENT_CHART | 24 | 0.00 | 0.00 |
| PRESCRIPTION | 22 | 1.00 | 0.95 |
| PROCEDURE_RECORD | 22 | 0.00 | 0.00 |
| RADIOLOGY_REPORT | 22 | 0.55 | 1.00 |

Top confusions, pickle (truth -> Even class: pages): CONSENT_FORM->PRESCRIPTION: 39; IMPLANT_RECORD->PRESCRIPTION: 22; IDENTITY_DOCUMENT->PRESCRIPTION: 18; OTHER->PRESCRIPTION: 17; BLANK->PRESCRIPTION: 16; MEDICOLEGAL->PRESCRIPTION: 16; ADMIN_RECORD->PRESCRIPTION: 15; CLINICAL_NOTES->PRESCRIPTION: 13

Top confusions, Go LLM: CONSENT_FORM->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 38; IDENTITY_DOCUMENT->OTHER: 22; IMPLANT_RECORD->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 19; ADMIN_RECORD->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 18; PROCEDURE_RECORD->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 17; BLANK->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 15; ADMIN_RECORD->OTHER: 10; MEDICOLEGAL->OTHER: 9

## 2. OCR text

Not measured for the Docs API (see above). Gemini Flash substitute text was used downstream. The ocr-bakeoff lane scores Document AI separately once a processor exists.

## 3. Field extraction vs Opus-on-image reference

Reference: Opus 5.5 on the page image, 79 pages (lab 22, discharge 35, prescription 22; each page treated as one document), 0.023 USD and 5.0 s per page. Reference is itself a model, not human truth: scores measure agreement. Names compare by fuzzy match (token-set >= 80), lists by fuzzy-matched F1 (>= 85), dates by exact yyyy-mm-dd, UHID by exact alphanumeric match where the reference has one. 'n' is documents scored for that field; many are small. '-' = the extractor has no such field.

**Lab Report**

| Extractor | patient_name | uhid | report_date | test_names_f1 | test_name+value_f1 | USD/doc | s/doc |
|---|---|---|---|---|---|---|---|
| Even Python prompt on text (Gemini sub) | 0.91 (n=22) | - | 0.62 (n=16) | 0.94 (n=21) | 0.94 (n=21) | 0.0028 | 3.1 |
| Gemini 3.5 Flash direct on image | 0.95 (n=22) | 1.00 (n=13) | 1.00 (n=16) | 0.94 (n=21) | 0.93 (n=21) | 0.0021 | 2.6 |
| Sonnet 5.5 direct on image | 1.00 (n=22) | 0.92 (n=13) | 1.00 (n=16) | 0.95 (n=21) | 0.95 (n=21) | 0.0217 | 6.1 |

**Discharge Summary**

| Extractor | patient_name | uhid | admission_date | discharge_date | diagnoses_f1 | medicines_f1 | USD/doc | s/doc |
|---|---|---|---|---|---|---|---|---|
| Even Python prompt on text (Gemini sub) | - | - | 0.69 (n=13) | 0.58 (n=12) | 0.76 (n=11) | 0.64 (n=14) | 0.0009 | 1.4 |
| Gemini 3.5 Flash direct on image | 0.97 (n=35) | 0.67 (n=12) | 1.00 (n=13) | 1.00 (n=12) | 0.56 (n=15) | 0.76 (n=15) | 0.0006 | 1.3 |
| Sonnet 5.5 direct on image | 1.00 (n=35) | 0.92 (n=12) | 0.92 (n=13) | 0.92 (n=12) | 0.87 (n=10) | 0.96 (n=14) | 0.0110 | 3.0 |

**Prescription**

| Extractor | patient_name | uhid | doctor_name | prescription_date | medicines_f1 | USD/doc | s/doc |
|---|---|---|---|---|---|---|---|
| Even Python prompt on text (Gemini sub) | 1.00 (n=22) | - | 0.77 (n=22) | 0.69 (n=13) | 0.85 (n=21) | 0.0005 | 1.1 |
| Even Go vision prompt (gemini-3.5-flash) | 1.00 (n=22) | - | 0.95 (n=22) | 0.85 (n=13) | - | 0.0011 | 1.6 |
| Gemini 3.5 Flash direct on image | 1.00 (n=22) | 1.00 (n=7) | 0.95 (n=22) | 0.77 (n=13) | 0.81 (n=21) | 0.0006 | 1.4 |
| Sonnet 5.5 direct on image | 1.00 (n=22) | 1.00 (n=7) | 1.00 (n=22) | 0.92 (n=13) | 0.87 (n=21) | 0.0112 | 2.9 |

Prescription tests-advised F1 not reported: only 1-2 pages had tests advised in the reference.

## 4. Cost and latency (assumed list prices, unverified: Gemini Flash 0.30/2.50, Sonnet 3/15, Opus 5/25 USD per 1M tokens in/out; Document AI 1.50 per 1000 pages)

See per-extractor columns above and the classification table. Gemini Flash reasoning disabled (thinking budget 0) for all runs.

