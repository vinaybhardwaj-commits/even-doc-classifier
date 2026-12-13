"""Score Modal-served model runs with the EXISTING scorers (classifier.ocr.score, classifier.bench_docsapi.score; logic unchanged) and write results/MEDGEMMA-2026-12-11.md (numbers only).
  python medgemma/report_mg.py name1,name2,... [label=name ...]   names = engine labels written by run_bench.py"""
import os, sys, json, inspect, collections
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from classifier.ocr import score as os_, common as oc, metrics
from classifier.bench_docsapi import score as ds, common as dc
from classifier.bench_docsapi.extract import TYPES

RUNS = os.path.expanduser("~/rcr/medgemma/runs.jsonl")
GPU_USD_HR = {"L4": 0.80, "A10G": 1.10, "L40S": 1.95, "A100": 2.50, "H100": 3.95}   # Modal list prices, unverified
REF_ENGINES = ["sonnet", "opus"]

def runs():
    r = collections.defaultdict(dict)
    for l in open(RUNS):
        j = json.loads(l); r[j["name"]][j["task"]] = j
    return r

def usd_per_page(run):
    return run["gpu_s"] / run["pages"] * GPU_USD_HR[run["gpu"]] / 3600

def ext_scores_for(names):
    """ds.ext_scores with the extractor list swapped (source-patched; scoring logic untouched)."""
    src = inspect.getsource(ds.ext_scores).replace('("even_py", "even_py_docai", "even_go", "gem", "sonnet")', repr(tuple(names)))
    src = src.replace('{"even_py": "gflash", "even_py_docai": "gflash", "even_go": "gflash", "gem": "gflash", "sonnet": "sonnet"}[ex]', '"sonnet" if ex == "sonnet" else "gflash"')
    ns = dict(vars(ds)); exec(src, ns); return ns["ext_scores"]()

def main(names):
    rr = runs()
    for n in names:
        if "ocr" in rr[n]: os_.PAGE_PRICE[n] = usd_per_page(rr[n]["ocr"])
    ocr, strata = os_.load_all(REF_ENGINES + names)
    order = ["ALL", "printed_filled", "handwritten", "tables", "outside_reports", "poor_scans", "kannada"]
    L = ["# MedGemma 2 on Modal vs Sonnet/Opus, 11 Dec 2026 (numbers only)\n",
         "OCR: 200 pages of the OCR bake-off (same sample, scorer and Opus-reconciled reference; the reference favours Anthropic engines). Extraction: 79 pages of the docs-api bench against the Opus-on-image reference. Prompts: v2 TRANSCRIBE_PROMPT (read) and v2 class schema prompt (extract), identical for every engine. Modal rows: greedy decoding, vLLM batch 32, one container.",
         "$/page for Modal rows = GPU seconds per page at full batch utilisation x Modal list GPU price (unverified), excluding cold start and idle time. Sonnet/Opus rows use the bake-off assumed list prices.\n"]
    for s in order:
        L += [f"\n### OCR: {s}\n", "| engine | n | CER | median CER | CER>50% | WER | field acc | Kannada CER | row layout | s/page | $/page |", "|---|---|---|---|---|---|---|---|---|---|---|"]
        for e, res in ocr.items():
            m = res.get(s)
            if m: L.append(f"| {e} | {m['n']} | {os_.fmt(m['cer'],1)} | {os_.fmt(m['cer_median'],1)} | {os_.fmt(m['cer_over50'],1)} | {os_.fmt(m['wer'],1)} | {os_.fmt(m['field_acc'],1)} | {os_.fmt(m['kannada_cer'],1)} | {os_.fmt(m['layout'],1)} | {m['latency_s']:.2f} | {m['cost_per_page']:.4f} |")
    # loop/truncation diagnostics: zero-shot small models often repeat a dotted line until max_tokens. Raw scores above include those pages.
    L += ["\n### Truncation diagnostics (OCR, all 200 pages)\n", "Pages that hit the 5000-token output cap (repetition loop) and CER with every page's CER clipped at 100% (a runaway page counts as 100%, not 1000%).\n",
          "| engine | pages at token cap | CER clipped at 100% | median CER |", "|---|---|---|---|"]
    ref = {r["id"]: r["text"] for r in oc.read_jsonl(os.path.join(oc.WORK, "out", "reference.jsonl")) if "error" not in r}
    for n in REF_ENGINES + names:
        rows = [r for r in oc.read_jsonl(os.path.join(oc.WORK, "out", f"{n}.text.jsonl")) if "error" not in r and r["id"] in ref]
        cs = [metrics.cer(r["text"], ref[r["id"]]) for r in rows]
        if not cs: continue  # extraction-only engine
        cap = sum(r.get("finish") == "length" for r in rows) if n in names else "-"
        L.append(f"| {n} | {cap} / {len(rows)} | {sum(min(c, 1.0) for c in cs) / len(cs) * 100:.1f}% | {sorted(cs)[len(cs) // 2] * 100:.1f}% |")
    ex = ext_scores_for(names + ["sonnet"])
    cols = {"LAB_REPORT": ["patient_name", "uhid", "report_date", "test_names_f1", "test_name+value_f1"], "DISCHARGE_SUMMARY": ["patient_name", "uhid", "admission_date", "discharge_date", "diagnoses_f1", "medicines_f1"],
            "PRESCRIPTION": ["patient_name", "uhid", "doctor_name", "prescription_date", "medicines_f1"]}
    for t, c in cols.items():
        L += [f"\n### Extraction: {t}\n", "| engine | " + " | ".join(c) + " | s/doc |", "|---|" + "---|" * (len(c) + 1)]
        for e in ["sonnet"] + names:
            m = ex.get(e, {}).get(t)
            if m: L.append(f"| {e} | " + " | ".join("-" if k not in m else f"{m[k]['score']:.2f} (n={m[k]['n']})" for k in c) + f" | {m['_latency_mean_s']:.2f} |")
    L += ["\n### Throughput and cost (Modal)\n", "| engine | task | pages | GPU | GPU s | pages/hour | $/page |", "|---|---|---|---|---|---|---|"]
    for n in names:
        for t, r in rr[n].items(): L.append(f"| {n} | {t} | {r['pages']} | {r['gpu']} | {r['gpu_s']:.0f} | {r['pages'] / r['gpu_s'] * 3600:.0f} | {usd_per_page(r):.4f} |")
    # within-1-point marks: CER (OCR) and field acc, vs Sonnet (Opus for handwritten)
    L += ["\n### Page types within 1 point of the reference engine (CER <= ref + 1 pt and field acc >= ref - 1 pt)\n", "| engine | page type | vs | CER | ref CER | field acc | ref field acc | within 1 pt |", "|---|---|---|---|---|---|---|---|"]
    for n in names:
        for s in order[1:]:
            ref = "opus" if s == "handwritten" else "sonnet"; a, b = ocr[n].get(s), ocr[ref].get(s)
            if not a or not b: continue
            ok = a["cer"] <= b["cer"] + 0.01 and (a["field_acc"] or 0) >= (b["field_acc"] or 0) - 0.01
            L.append(f"| {n} | {s} | {ref} | {a['cer']*100:.1f}% | {b['cer']*100:.1f}% | {os_.fmt(a['field_acc'],1)} | {os_.fmt(b['field_acc'],1)} | {'YES' if ok else 'no'} |")
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "MEDGEMMA-2026-12-11.md")
    open(out, "w").write("\n".join(L) + "\n"); print("\n".join(L))

if __name__ == "__main__": main(sys.argv[1].split(","))
