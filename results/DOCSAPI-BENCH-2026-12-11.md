# Docs API / docclassify benchmark on EHRC pages, 11 Dec 2026

Even stack = monorepo commit fac9807c59 (read-only copy at ~/docsapi_src, nothing copied into git). Pages and outputs are PHI and stay under ~/rcr/bench.

## What ran and what did not

- **Docs API OCR (Document AI, us, processor 85d2ee504b439323): ran on all 400 pages through Even's own `ocr.py doc_ai_text_extraction` + `rearrange_doc_ai_text`** (PNG pages have no FITZ text layer, so this is the EVEN_PROD path). Mean 2.3 s/page, 1 empty page, list price 1.50 USD per 1000 pages (unverified). First attempt hit the per-minute quota; reran with 3 workers and retry.
- **Gemini-substitute OCR** (first pass, kept for comparison): Gemini 3.5 Flash transcription, 2.84 USD per 1000 pages at assumed prices, 3.4 s/page. Rows marked *gemini text* use it; rows marked *DocAI text* are the real Even stack.
- **/classify_doc pickle**: loads and runs locally, but only on Python 3.11 + dill 0.3.7 + scikit-learn 1.4.1.post1 (numpy 1.26.4). On Python 3.10 it fails: `ModuleNotFoundError: __builtin__` without dill, then `SystemError: unknown opcode` inside the dill-pickled `pre_process_text` (bytecode from a 3.11 interpreter). Pipeline = preprocess -> TF-IDF -> logistic regression, 9 classes. Endpoint rule: under 20 words -> HTTP 400 (counted as rejected).
- **Go ClassifyDoc LLM path** (feature flag LLM_FOR_CLASSIFY_DOCUMENT): prompt read from the Go source; model openai DefaultMiniModel **substituted by Gemini 3.5 Flash**.
- **Extraction**: Even Python `/extract_metadata` and `/extract_multiple_digital_values` prompts run with Gemini 3.5 Flash in place of gpt-4o-mini. The Go proto schemas (docclassifypb) are not in the copied tree, so discharge/prescription schemas use the Go `ExtractedSummary` field list and a plausible prescription field list. The Go prescription vision prompt (gemini-3.5-flash) ran as is, minus booked items.
- Not covered: /extract (invoice), invoice extractors, radiology and diagnostic extractors, /similar_images (needs Qdrant), fraud/handwriting inspector (extract_doc_metadata.go: a quality and AI-fake screen, not a field extractor).

## Test set

400 pages: 200 blind-key pages (truth = Opus blind key) + 200 more drawn to equalise our L1 classes (truth = our final label; key agrees with our final label on 190/200 at form level, 192/200 at L1). The set is class-balanced, not natural-frequency, so the overall accuracy figures below are not what production would see.

## 1. Classification vs our L1

Class mapping Even -> our L1: BIRTH_CERTIFICATE, IMMUN_CERTIFICATE -> CERTIFICATE; LAB_REPORT, PRESCRIPTION, INVOICE, DISCHARGE_SUMMARY, RADIOLOGY_REPORT, DIAGNOSTIC_REPORT -> same; INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES -> CLINICAL_NOTES; OTHER (LLM path only) -> OTHER.
**Our L1 classes with no Even class (accuracy structurally 0, apart from OTHER on the LLM path):** CONSENT_FORM, ADMIN_RECORD, PATIENT_CHART, PROCEDURE_RECORD, IDENTITY_DOCUMENT, IMPLANT_RECORD, MEDICOLEGAL, CLAIM_FORM, BLANK, RADIOLOGY_IMAGE, CLINICAL_PHOTO, BANK_DOCUMENT, TC_DOCS, NON_MEDICAL, MULTIPLE. The pickle has no OTHER, so it forces every such page into one of 9 classes.

| Metric | pickle, DocAI text | pickle, gemini text | Go LLM, DocAI text | Go LLM, gemini text |
|---|---|---|---|---|
| Overall (400 pages) | 0.278 | 0.285 | 0.405 | 0.400 |
| On classes Even has a bucket for (189 pages) | 0.587 | 0.603 | 0.857 | 0.847 |
| Blind-key pages only (200) | 0.260 | 0.270 | 0.365 | 0.365 |
| Rejected (<20 words) / parse errors | 13 / 0 | 13 / 0 | 0 / 0 | 0 / 1 |
| Classifier-call cost per page | ~0 (CPU) | ~0 (CPU) | 0.22 USD per 1000 | 0.37 USD per 1000 |
| Classifier-call latency | <10 ms | <10 ms | 0.9 s | 0.9 s |
| Our classifier on the 200 key pages (final label vs key, L1) | 0.960 | | | |

Per our L1 class (accuracy, n):

| L1 class | n | pickle DocAI | pickle gemini | Go LLM DocAI | Go LLM gemini |
|---|---|---|---|---|---|
| ADMIN_RECORD | 28 | 0.00 | 0.00 | 0.00 | 0.00 |
| BLANK | 22 | 0.00 | 0.00 | 0.00 | 0.00 |
| CLAIM_FORM | 3 | 0.00 | 0.00 | 0.00 | 0.00 |
| CLINICAL_NOTES | 22 | 0.00 | 0.09 | 0.73 | 0.59 |
| CONSENT_FORM | 46 | 0.00 | 0.00 | 0.00 | 0.00 |
| DIAGNOSTIC_REPORT | 22 | 0.91 | 0.95 | 1.00 | 0.91 |
| DISCHARGE_SUMMARY | 35 | 0.91 | 0.91 | 0.89 | 0.89 |
| IDENTITY_DOCUMENT | 22 | 0.00 | 0.00 | 0.00 | 0.00 |
| IMPLANT_RECORD | 22 | 0.00 | 0.00 | 0.00 | 0.00 |
| INVOICE | 22 | 0.77 | 0.73 | 0.73 | 0.82 |
| LAB_REPORT | 22 | 0.36 | 0.41 | 1.00 | 1.00 |
| MEDICOLEGAL | 22 | 0.00 | 0.00 | 0.00 | 0.00 |
| OTHER | 22 | 0.00 | 0.00 | 0.59 | 0.59 |
| PATIENT_CHART | 24 | 0.00 | 0.00 | 0.00 | 0.00 |
| PRESCRIPTION | 22 | 1.00 | 1.00 | 0.95 | 0.95 |
| PROCEDURE_RECORD | 22 | 0.00 | 0.00 | 0.00 | 0.00 |
| RADIOLOGY_REPORT | 22 | 0.55 | 0.55 | 0.95 | 1.00 |

Top confusions, pickle on DocAI text (truth -> Even class: pages): CONSENT_FORM->PRESCRIPTION: 40; IMPLANT_RECORD->PRESCRIPTION: 22; CLINICAL_NOTES->PRESCRIPTION: 19; IDENTITY_DOCUMENT->PRESCRIPTION: 17; OTHER->PRESCRIPTION: 17; BLANK->PRESCRIPTION: 17; MEDICOLEGAL->PRESCRIPTION: 17; ADMIN_RECORD->PRESCRIPTION: 15

Top confusions, Go LLM on DocAI text: CONSENT_FORM->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 34; IDENTITY_DOCUMENT->OTHER: 22; IMPLANT_RECORD->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 19; ADMIN_RECORD->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 18; PROCEDURE_RECORD->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 17; BLANK->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 15; CONSENT_FORM->OTHER: 12; MEDICOLEGAL->INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES: 11

## 2. OCR text

Docs API text saved per page under ~/rcr/bench/ocr_docai/<id>.json (field `text`) for the ocr-bakeoff lane to score. Not scored for CER here: see that lane. Empty pages: 1 of 400 DocAI, 0 of 400 Gemini.

## 3. Field extraction vs Opus-on-image reference

Reference: Opus 5.5 on the page image, 79 pages (lab 22, discharge 35, prescription 22; each page treated as one document), 0.023 USD and 5.0 s per page. Reference is itself a model, not human truth: scores measure agreement. Names compare by fuzzy match (token-set >= 80), lists by fuzzy-matched F1 (>= 85), dates by exact yyyy-mm-dd, UHID by exact alphanumeric match where the reference has one. 'n' is documents scored for that field; many are small. '-' = the extractor has no such field.

**Lab Report**

| Extractor | patient_name | uhid | report_date | test_names_f1 | test_name+value_f1 | USD/doc | s/doc |
|---|---|---|---|---|---|---|---|
| Even Python prompt, DocAI text (Gemini LLM sub) | 0.91 (n=22) | - | 0.62 (n=16) | 0.69 (n=21) | 0.68 (n=21) | 0.0027 | 2.8 |
| Even Python prompt, gemini text (Gemini LLM sub) | 0.91 (n=22) | - | 0.62 (n=16) | 0.94 (n=21) | 0.94 (n=21) | 0.0028 | 3.1 |
| Gemini 3.5 Flash direct on image | 0.95 (n=22) | 1.00 (n=13) | 1.00 (n=16) | 0.94 (n=21) | 0.93 (n=21) | 0.0021 | 2.6 |
| Sonnet 5.5 direct on image | 1.00 (n=22) | 0.92 (n=13) | 1.00 (n=16) | 0.95 (n=21) | 0.95 (n=21) | 0.0217 | 6.1 |

**Discharge Summary**

| Extractor | patient_name | uhid | admission_date | discharge_date | diagnoses_f1 | medicines_f1 | USD/doc | s/doc |
|---|---|---|---|---|---|---|---|---|
| Even Python prompt, DocAI text (Gemini LLM sub) | - | - | 0.62 (n=13) | 0.50 (n=12) | 0.76 (n=11) | 0.65 (n=15) | 0.0008 | 1.3 |
| Even Python prompt, gemini text (Gemini LLM sub) | - | - | 0.69 (n=13) | 0.58 (n=12) | 0.76 (n=11) | 0.64 (n=14) | 0.0009 | 1.4 |
| Gemini 3.5 Flash direct on image | 0.97 (n=35) | 0.67 (n=12) | 1.00 (n=13) | 1.00 (n=12) | 0.56 (n=15) | 0.76 (n=15) | 0.0006 | 1.3 |
| Sonnet 5.5 direct on image | 1.00 (n=35) | 0.92 (n=12) | 0.92 (n=13) | 0.92 (n=12) | 0.87 (n=10) | 0.96 (n=14) | 0.0110 | 3.0 |

**Prescription**

| Extractor | patient_name | uhid | doctor_name | prescription_date | medicines_f1 | USD/doc | s/doc |
|---|---|---|---|---|---|---|---|
| Even Python prompt, DocAI text (Gemini LLM sub) | 0.86 (n=22) | - | 0.91 (n=22) | 0.62 (n=13) | 0.57 (n=21) | 0.0004 | 1.0 |
| Even Python prompt, gemini text (Gemini LLM sub) | 1.00 (n=22) | - | 0.77 (n=22) | 0.69 (n=13) | 0.85 (n=21) | 0.0005 | 1.1 |
| Even Go vision prompt (gemini-3.5-flash) | 1.00 (n=22) | - | 0.95 (n=22) | 0.85 (n=13) | - | 0.0011 | 1.6 |
| Gemini 3.5 Flash direct on image | 1.00 (n=22) | 1.00 (n=7) | 0.95 (n=22) | 0.77 (n=13) | 0.81 (n=21) | 0.0006 | 1.4 |
| Sonnet 5.5 direct on image | 1.00 (n=22) | 1.00 (n=7) | 1.00 (n=22) | 0.92 (n=13) | 0.87 (n=21) | 0.0112 | 2.9 |

Prescription tests-advised F1 not reported: only 1-2 pages had tests advised in the reference.

## 4. Cost and latency (assumed list prices, unverified: Gemini Flash 0.30/2.50, Sonnet 3/15, Opus 5/25 USD per 1M tokens in/out; Document AI 1.50 per 1000 pages)

OCR: Document AI 1.50 USD per 1000 pages (2.3 s/page) vs Gemini substitute 2.84 USD per 1000 (3.4 s/page). Full Even text path per page = OCR + classifier/extractor call, e.g. DocAI + Go LLM classify = about 1.72 USD per 1000 pages; DocAI + pickle = 1.50 per 1000.
See per-extractor columns above and the classification table. Gemini Flash reasoning disabled (thinking budget 0) for all runs.

