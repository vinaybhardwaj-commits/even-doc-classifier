"""Kannada CER (mean + median; markup stripped for dots.mocr) per system on kn100 and kn-own-holdout (and its r7-unseen subset).
python medgemma/score_kn_compare.py <label>=<jsonl|scores json> ...   dots: ~/rcr/r12/dots (dots_*.jsonl with id,text,set)  | medgemma: ~/rcr/<kn100|kn_own_holdout>/scores_<name>_fb.json (rows kn_cer) 
Printed vs handwritten is not labelled in the sets; the dots comparison is reported on all pages and on pages with <= 1 handwriting-style flag is NOT attempted -- see report."""
import sys, os, json, re, statistics as st
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); from classifier.ocr import metrics as M
R = os.path.expanduser("~/rcr"); clean = lambda t: re.sub(r"[#*`]+", "", re.sub(r"<[^>]+>", " ", t or ""))
refs = {d: json.load(open(f"{R}/{d}/reference.json")) for d in ("kn100", "kn_own_holdout")}
unseen = set(json.load(open(f"{R}/kn_own_holdout/r7_unseen.json"))) if os.path.exists(f"{R}/kn_own_holdout/r7_unseen.json") else set()
def per_page(spec):
    p = spec; out = {}
    if p.endswith(".jsonl"):
        for l in open(p):
            d = json.loads(l); out[d["id"]] = (M.kannada_cer(clean(d.get("text")), refs[d["set"]][d["id"]]), M.cer(clean(d.get("text")), refs[d["set"]][d["id"]]))
    else:
        for x in json.load(open(p))["rows"]: out[x["id"]] = (x["kn_cer"], x["cer"])
    return out
def summ(v, ids):
    k = [v[i][0] for i in ids if i in v and v[i][0] is not None]; c = [v[i][1] for i in ids if i in v]
    return f"n={len(k)} kn mean {st.mean(k):.3f} med {st.median(k):.3f} | overall CER mean {st.mean(c):.3f} med {st.median(c):.3f}" if k else "n=0"
for a in sys.argv[1:]:
    label, specs = a.split("=", 1); v = {}
    for sp in specs.split(","): v.update(per_page(os.path.expanduser(sp)))
    print(label); [print("  ", n, summ(v, ids)) for n, ids in (("kn100", refs["kn100"]), ("kn-own-holdout", refs["kn_own_holdout"]), ("kn-own-holdout r7-unseen", unseen))]
