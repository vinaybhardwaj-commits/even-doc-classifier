"""C10 UNSURE analysis for the next round (CPU only, saved outputs). UNSURE = the page the 95%-target per-code thresholds send to the pipeline, on the calib split (n=5434) and the 396 blind keys.
Counts by (true code -> C10's raw predicted code), share that are PROGRESS_NOTE / HANDWRITTEN_NOTE_UNTITLED by true code, and verified labels on disk per top-unsure code (c10 cls train/val/calib targets = verified).
python medgemma/cycle/c10_unsure.py --thresholds routing/c10-thresholds-95.json --out .bc/UNSURE.md"""
import argparse, collections, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, "..")); sys.path.insert(0, os.path.join(HERE, "..", ".."))
from classifier.run import c10 as K
RCR = os.path.expanduser("~/rcr"); C10 = RCR + "/medgemma/c10"; BACK = ("PROGRESS_NOTE", "HANDWRITTEN_NOTE_UNTITLED")
def J(p): return {r["id"]: r for r in map(json.loads, open(p)) if r.get("id")}
def unsure_rows(pred, truth, thr):
    out = []
    for i, r in pred.items():
        if i not in truth: continue
        code = r.get("form_code"); d, why = thr.decide(code, r.get("conf_seq"), r.get("title_text"))
        if d == "UNSURE": out.append((i, truth[i], code or "NONE", why))
    return out
def pairs(rows, k=15):
    c = collections.Counter((t, p) for _, t, p, _ in rows); return c.most_common(k)
def main(a):
    thr = K.Thresholds.load(a.thresholds); cal = J(C10 + "/eval/out_c10_calib.jsonl"); keys = J(C10 + "/eval/out_c10_keys.jsonl"); ct = {}; src = {}; ver = collections.defaultdict(collections.Counter); seen = {}
    for f in ("train", "val", "calib"):
        for l in open(f"{C10}/cls/{f}.jsonl"):
            r = json.loads(l); code = json.loads(r["target"])["form_code"]
            if f == "calib": ct[r["id"]] = code
            if r["id"] in seen: continue
            seen[r["id"]] = 1; ver[code][r["source"]] += 1
    sys.path.insert(0, os.path.join(HERE, "..")); from cycle import r8_score as S8
    T = S8.truth(); kt = {i: T[i]["truth"] for i in T}; kinfo = T
    out = [f"# C10 UNSURE analysis (thresholds {os.path.basename(a.thresholds)}, target {thr.target:.0%})", "", "CPU only, saved C10 outputs (eval/out_c10_calib.jsonl, out_c10_keys.jsonl). UNSURE = model said UNSURE, or confidence below the code's threshold. `true -> predicted` = answer-key / verified label -> C10's raw code.", ""]
    res = {}
    for name, pred, truth in (("calib split", cal, ct), ("blind keys (396)", keys, kt)):
        rows = unsure_rows(pred, truth, thr); n = len([i for i in pred if i in truth]); res[name] = rows
        out += [f"## {name}: {len(rows)} UNSURE of {n} ({len(rows) / n:.1%})", "", "| rank | true code | C10 predicted | pages | of which C10 was right |", "|---|---|---|---|---|"]
        for k, ((t, p), c) in enumerate(pairs(rows), 1): out.append(f"| {k} | {t} | {p} | {c} | {'yes (just low confidence)' if t == p else 'no'} |")
        right = sum(1 for _, t, p, _ in rows if t == p); bt = collections.Counter(t for _, t, _, _ in rows)
        out += ["", f"- UNSURE pages where C10's raw answer was right: {right} of {len(rows)} ({right / max(1, len(rows)):.0%}); reasons: {dict(collections.Counter(w for *_, w in rows))}"]
        for b in BACK: out.append(f"- true {b}: {bt[b]} UNSURE pages = {bt[b] / max(1, len(rows)):.1%} of all UNSURE; {bt[b] / max(1, sum(1 for i in pred if truth.get(i) == b)):.0%} of all {b} pages in the slice are UNSURE")
        both = sum(bt[b] for b in BACK); out += [f"- back-of-chart pages (PROGRESS_NOTE + HANDWRITTEN_NOTE_UNTITLED, by true code): {both} = {both / max(1, len(rows)):.1%} of UNSURE", ""]
        if name.startswith("blind"):
            for h in ("EHRC", "EHBR"):
                s = [r for r in rows if kinfo[r[0]]["hosp"] == h]; out.append(f"- {h}: {len(s)} UNSURE; untitled {sum(1 for r in s if not kinfo[r[0]]['titled'])}")
            out.append("")
    both_rows = res["calib split"] + res["blind keys (396)"]; top = [t for t, _ in collections.Counter(t for _, t, _, _ in both_rows).most_common(15)]
    pred_top = collections.Counter(p for _, _, p, _ in both_rows)
    out += ["## Verified labels on disk for the top-15 true codes of UNSURE (calib + keys pooled)", "", "Verified = c10 train / val / calib targets (title_rule / continuation / ink / blind_untitled = Sonnet+Opus blind agreement). Keys are held out and not counted.", "",
            "| true code | UNSURE pages (calib+keys) | verified labels on disk | of which blind_untitled | title_rule | continuation | ink | calib answers (own threshold needs >= 25) |", "|---|---|---|---|---|---|---|---|"]
    for t in top:
        v = ver[t]; out.append(f"| {t} | {sum(1 for _, x, _, _ in both_rows if x == t)} | {sum(v.values())} | {v['blind_untitled']} | {v['title_rule']} | {v['continuation']} | {v['ink']} | {thr.counts.get(t, 0)} |")
    out += ["", "Predicted codes most often attached to UNSURE pages (pooled): " + ", ".join(f"{c} ({n})" for c, n in pred_top.most_common(10)), ""]
    open(a.out, "w").write("\n".join(out) + "\n"); print("\n".join(out))
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--thresholds", required=True); ap.add_argument("--out", required=True); main(ap.parse_args())
