"""Render results/DOCSAPI-BENCH-2026-12-11.md from WORK/summary.json (numbers only; no page text, no identifiers)."""
import json
from .common import *
o = json.load(open(f"{WORK}/summary.json")); c = o["classification"]; e = o["extraction"]; s = sample()
f = lambda x: "n/a" if x is None else f"{x:.2f}"
L = []; A = L.append
A("# Docs API / docclassify benchmark on EHRC pages, 11 Dec 2026\n")
A("Even stack = monorepo commit fac9807c59 (read-only copy at ~/docsapi_src, nothing copied into git). Pages and outputs are PHI and stay under ~/rcr/bench.\n")
A("## What ran and what did not\n")
A("- **Docs API OCR (Document AI, us): NOT run.** clinical-infra has no Document AI processor in `us` (list_processors returns none) and creating one was not authorised. On PNG pages FITZ has no text layer, so EVEN_PROD OCR = Document AI only. The ocr-bakeoff lane reached the same finding. No text was saved to ~/rcr/bench/docsapi_text/.")
A(f"- **Substitute OCR text**: Gemini 3.5 Flash transcription (Vertex), {o['ocr_substitute']['cost_per_page_usd']*1000:.2f} USD per 1000 pages at assumed list prices, {o['ocr_substitute']['latency_mean_s']:.1f} s/page. Every number below for Even's text-based models is therefore 'Even's model on good OCR text'; real Document AI text could score lower.")
A("- **/classify_doc pickle**: loads and runs locally, but only on Python 3.11 + dill 0.3.7 + scikit-learn 1.4.1.post1 (numpy 1.26.4). On Python 3.10 it fails: `ModuleNotFoundError: __builtin__` without dill, then `SystemError: unknown opcode` inside the dill-pickled `pre_process_text` (bytecode from a 3.11 interpreter). Pipeline = preprocess -> TF-IDF -> logistic regression, 9 classes. Endpoint rule: under 20 words -> HTTP 400 (counted as rejected).")
A("- **Go ClassifyDoc LLM path** (feature flag LLM_FOR_CLASSIFY_DOCUMENT): prompt read from the Go source; model openai DefaultMiniModel **substituted by Gemini 3.5 Flash**.")
A("- **Extraction**: Even Python `/extract_metadata` and `/extract_multiple_digital_values` prompts run with Gemini 3.5 Flash in place of gpt-4o-mini. The Go proto schemas (docclassifypb) are not in the copied tree, so discharge/prescription schemas use the Go `ExtractedSummary` field list and a plausible prescription field list. The Go prescription vision prompt (gemini-3.5-flash) ran as is, minus booked items.")
A("- Not covered: /extract (invoice), invoice extractors, radiology and diagnostic extractors, /similar_images (needs Qdrant), fraud/handwriting inspector (extract_doc_metadata.go: a quality and AI-fake screen, not a field extractor).\n")
A("## Test set\n")
n = len(s); A(f"{n} pages: 200 blind-key pages (truth = Opus blind key) + 200 more drawn to equalise our L1 classes (truth = our final label; key agrees with our final label on 190/200 at form level, 192/200 at L1). The set is class-balanced, not natural-frequency, so the overall accuracy figures below are not what production would see.\n")
A("## 1. Classification vs our L1\n")
A("Class mapping Even -> our L1: BIRTH_CERTIFICATE, IMMUN_CERTIFICATE -> CERTIFICATE; LAB_REPORT, PRESCRIPTION, INVOICE, DISCHARGE_SUMMARY, RADIOLOGY_REPORT, DIAGNOSTIC_REPORT -> same; INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES -> CLINICAL_NOTES; OTHER (LLM path only) -> OTHER.")
A("**Our L1 classes with no Even class (accuracy structurally 0, apart from OTHER on the LLM path):** CONSENT_FORM, ADMIN_RECORD, PATIENT_CHART, PROCEDURE_RECORD, IDENTITY_DOCUMENT, IMPLANT_RECORD, MEDICOLEGAL, CLAIM_FORM, BLANK, RADIOLOGY_IMAGE, CLINICAL_PHOTO, BANK_DOCUMENT, TC_DOCS, NON_MEDICAL, MULTIPLE. The pickle has no OTHER, so it forces every such page into one of 9 classes.\n")
A("| Metric | Docs API pickle | Go LLM (Gemini sub) |\n|---|---|---|")
p, g = c["docsapi_pickle"], c["go_llm_gemini"]
A(f"| Overall (400 pages) | {p['overall']:.3f} | {g['overall']:.3f} |")
A(f"| On classes Even has a bucket for ({p['covered_n']} pages) | {p['covered_acc']:.3f} | {g['covered_acc']:.3f} |")
A(f"| Blind-key pages only ({p['blind_key_n']}) | {p['blind_key_acc']:.3f} | {g['blind_key_acc']:.3f} |")
A(f"| Rejected (<20 words) / parse errors | {p['rejected']} / {p['errors']} | {g['rejected']} / {g['errors']} |")
A(f"| Cost per page (classifier call only) | ~0 (CPU) | {g['cost_per_page_usd']*1000:.2f} USD per 1000 |")
A(f"| Latency per page | <10 ms | {g['latency_mean_s']:.1f} s |")
A("| Our classifier on the 200 key pages (final label vs key, L1) | 0.960 | |\n")
A("Per our L1 class (accuracy, n):\n\n| L1 class | n | pickle | Go LLM |\n|---|---|---|---|")
for k, v in p["per_class"].items(): A(f"| {k} | {v['n']} | {v['acc']:.2f} | {g['per_class'][k]['acc']:.2f} |")
A("\nTop confusions, pickle (truth -> Even class: pages): " + "; ".join(f"{a}->{b}: {n_}" for a, b, n_ in p["top_confusions"][:8]))
A("\nTop confusions, Go LLM: " + "; ".join(f"{a}->{b}: {n_}" for a, b, n_ in g["top_confusions"][:8]) + "\n")
A("## 2. OCR text\n")
A("Not measured for the Docs API (see above). Gemini Flash substitute text was used downstream. The ocr-bakeoff lane scores Document AI separately once a processor exists.\n")
A("## 3. Field extraction vs Opus-on-image reference\n")
A(f"Reference: Opus 5.5 on the page image, {e['_ref']['docs']} pages (lab 22, discharge 35, prescription 22; each page treated as one document), {e['_ref']['cost_per_doc_usd']:.3f} USD and {e['_ref']['latency_mean_s']:.1f} s per page. Reference is itself a model, not human truth: scores measure agreement. Names compare by fuzzy match (token-set >= 80), lists by fuzzy-matched F1 (>= 85), dates by exact yyyy-mm-dd, UHID by exact alphanumeric match where the reference has one. 'n' is documents scored for that field; many are small. '-' = the extractor has no such field.\n")
names = dict(even_py="Even Python prompt on text (Gemini sub)", even_go="Even Go vision prompt (gemini-3.5-flash)", gem="Gemini 3.5 Flash direct on image", sonnet="Sonnet 5.5 direct on image")
for t, cols in (("LAB_REPORT", ["patient_name", "uhid", "report_date", "test_names_f1", "test_name+value_f1"]), ("DISCHARGE_SUMMARY", ["patient_name", "uhid", "admission_date", "discharge_date", "diagnoses_f1", "medicines_f1"]), ("PRESCRIPTION", ["patient_name", "uhid", "doctor_name", "prescription_date", "medicines_f1"])):
    A(f"**{t.replace('_', ' ').title()}**\n\n| Extractor | " + " | ".join(cols) + " | USD/doc | s/doc |\n|---|" + "---|" * (len(cols) + 2))
    for ex in ("even_py", "even_go", "gem", "sonnet"):
        m = e.get(ex, {}).get(t)
        if not m: continue
        A(f"| {names[ex]} | " + " | ".join(("-" if k not in m else f"{f(m[k]['score'])} (n={m[k]['n']})") for k in cols) + f" | {m['_cost_per_doc_usd']:.4f} | {m['_latency_mean_s']:.1f} |")
    A("")
A("Prescription tests-advised F1 not reported: only 1-2 pages had tests advised in the reference.\n")
A("## 4. Cost and latency (assumed list prices, unverified: Gemini Flash 0.30/2.50, Sonnet 3/15, Opus 5/25 USD per 1M tokens in/out; Document AI 1.50 per 1000 pages)\n")
A("See per-extractor columns above and the classification table. Gemini Flash reasoning disabled (thinking budget 0) for all runs.\n")
open(os.path.join(REPO, "results", "DOCSAPI-BENCH-2026-12-11.md"), "w").write("\n".join(L) + "\n")
