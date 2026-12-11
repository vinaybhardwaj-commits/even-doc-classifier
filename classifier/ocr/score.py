"""Score engines vs the adjudicated reference, per stratum. Writes numbers only (no page text, no ids)."""
import os, sys, json, statistics as st
from .common import *
from . import metrics
from .bench import sample_ids

# USD per 1M tokens (input, output). UNVERIFIED list-price assumptions -- edit before quoting cost externally.
PRICES = {"gflash": (0.30, 2.50), "opus": (5.0, 25.0), "sonnet": (3.0, 15.0), "qwen3vl": (0.53, 2.66)}
PAGE_PRICE = {"docai": 0.0015, "even_prod": 0.0015}  # USD/page, unverified list price (Document AI Enterprise OCR $1.50/1000 pages)
OUTDIR = lambda: os.path.join(WORK, "out")

def mean(xs):
    xs = [x for x in xs if x is not None]; return sum(xs) / len(xs) if xs else None

def score_engine(name, ref, text, fields_ref, strata, prices=PRICES):
    """ref: id->text; text: id->engine record; fields_ref: id->dict; strata: id->stratum. Returns {stratum: metrics}."""
    by = {}
    for i, r in text.items():
        if i not in ref: continue
        s = strata[i]; hyp = r["text"]
        row = {"cer": metrics.cer(hyp, ref[i]), "wer": metrics.wer(hyp, ref[i]), "kn": metrics.kannada_cer(hyp, ref[i]),
               "layout": metrics.row_preservation(hyp, ref[i]), "lat": r.get("latency_s"),
               "cost": PAGE_PRICE.get(name, 0) + (r.get("in_tok", 0) * prices.get(name, (0, 0))[0] + r.get("out_tok", 0) * prices.get(name, (0, 0))[1]) / 1e6}
        fh = metrics.field_hits(fields_ref.get(i) or {}, hyp); row["fh"], row["ft"] = fh
        for k in (s, "ALL"): by.setdefault(k, []).append(row)
    out = {}
    for k, rows in by.items():
        ft = sum(r["ft"] for r in rows)
        out[k] = {"n": len(rows), "cer": mean(r["cer"] for r in rows), "cer_median": st.median(r["cer"] for r in rows), "cer_over50": sum(r["cer"] > 0.5 for r in rows) / len(rows), "wer": mean(r["wer"] for r in rows),
                  "field_acc": (sum(r["fh"] for r in rows) / ft) if ft else None, "fields_n": ft,
                  "kannada_cer": mean(r["kn"] for r in rows), "layout": mean(r["layout"] for r in rows),
                  "latency_s": mean(r["lat"] for r in rows), "cost_per_page": mean(r["cost"] for r in rows)}
    return out

def fmt(x, pct=False):
    return "-" if x is None else (f"{x*100:.1f}%" if pct else f"{x:.3f}")

def table(results, strata_order):
    lines = []
    for s in strata_order:
        lines += [f"\n**{s}**\n", "| engine | n | CER | median CER | pages CER>50% | WER | field acc | Kannada CER | row layout | latency s | $/page |", "|---|---|---|---|---|---|---|---|---|---|---|"]
        for e, res in results.items():
            m = res.get(s)
            if m: lines.append(f"| {e} | {m['n']} | {fmt(m['cer'],1)} | {fmt(m['cer_median'],1)} | {fmt(m['cer_over50'],1)} | {fmt(m['wer'],1)} | {fmt(m['field_acc'],1)} | {fmt(m['kannada_cer'],1)} | {fmt(m['layout'],1)} | {m['latency_s']:.1f} | {m['cost_per_page']:.4f} |")
    return "\n".join(lines)

def load_all(engine_names):
    o = OUTDIR(); strata = {i: k for i, k in sample_ids()}
    ref = {r["id"]: r["text"] for r in read_jsonl(os.path.join(o, "reference.jsonl")) if "error" not in r}
    fref = {}
    for r in read_jsonl(os.path.join(o, "opus.fields.jsonl")):
        if "error" not in r: fref[r["id"]] = metrics.parse_json(r["text"]) or {}
    res = {}
    for e in engine_names:
        text = {r["id"]: r for r in read_jsonl(os.path.join(o, f"{e}.text.jsonl")) if "error" not in r}
        res[e] = score_engine(e, ref, text, fref, strata)
    return res, strata

if __name__ == "__main__":
    names = sys.argv[1:] or ["gflash", "opus", "sonnet", "qwen3vl"]
    res, strata = load_all(names); json.dump(res, open(os.path.join(WORK, "scores.json"), "w"), indent=1)
    print(table(res, ["ALL"] + sorted(set(strata.values()))))
