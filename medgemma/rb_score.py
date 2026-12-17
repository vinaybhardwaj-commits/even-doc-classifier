"""Reader B/C scoring helpers: table cell accuracy + CER/row layout per stratum, on any <name>.jsonl of {id,text}.
  python medgemma/rb_score.py tab <path_or_name> [...]      # OCR-200 'tables' stratum (name under ~/rcr/ocr_bakeoff/out/<name>.text.jsonl, or a path)
  python medgemma/rb_score.py strat <stratum> <name> [...]  # any OCR-200 stratum: CER median/mean, field acc via classifier.ocr.metrics.field_hits
Cell accuracy: each reference row (line with >=1 ' | ' or markdown pipes) is matched to the best hypothesis row (fuzzy >= 60, one-to-one); a reference cell counts when the same-index hypothesis cell, normalised, is equal or within edit ratio >= 0.9. Over all reference cells; unmatched rows score 0."""
import os, sys, json, re, statistics as st
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from rapidfuzz import fuzz
from classifier.ocr import metrics as M
W = os.path.expanduser("~/rcr/ocr_bakeoff")
def cells(line): 
    parts = [c.strip() for c in line.strip().strip("|").split("|")]; return [p for p in parts]
def isrow(l): return l.count("|") >= 1 and not re.fullmatch(r"[\s|:\-]+", l)
def cell_acc(hyp, ref):
    R = [cells(l) for l in ref.splitlines() if isrow(l)]; H = [cells(l) for l in (hyp or "").splitlines() if isrow(l)]
    if not R: return None, 0
    used = set(); ok = tot = 0
    for r in R:
        rs = " ".join(r); best, bi = -1, None
        for k, h in enumerate(H):
            if k in used: continue
            s = fuzz.ratio(M.norm(rs), M.norm(" ".join(h)))
            if s > best: best, bi = s, k
        tot += len(r)
        if bi is None or best < 60: continue
        used.add(bi); h = H[bi]
        for c, v in enumerate(r):
            if c < len(h) and (M.norm(v) == M.norm(h[c]) or fuzz.ratio(M.norm(v), M.norm(h[c])) >= 90): ok += 1
    return ok / tot, tot
def load(n):
    p = n if os.path.exists(n) else f"{W}/out/{n}.text.jsonl"; return {json.loads(l)["id"]: json.loads(l) for l in open(p)}
def ref_all():
    ref = {}
    for l in open(f"{W}/out/reference.jsonl"):
        d = json.loads(l)
        if "text" in d: ref[d["id"]] = d["text"]
    return ref
def tab(names, stratum="tables"):
    ref = ref_all(); ids = [i for i in json.load(open(f"{W}/sample.json"))[stratum] if i in ref]
    for n in names:
        o = load(n); cer, lay, ca, ct = [], [], [], 0
        for i in ids:
            h = (o.get(i) or {}).get("text") or ""; cer.append(M.cer(h, ref[i])); l = M.row_preservation(h, ref[i]); l is not None and lay.append(l)
            a, t = cell_acc(h, ref[i])
            if a is not None: ca.append(a * t); ct += t
        print(f"{os.path.basename(n)[:28]:28s} n={len(ids)} CER med {st.median(cer)*100:.1f} mean {st.mean(cer)*100:.1f} >50%: {sum(c>.5 for c in cer)} | row-layout {st.mean(lay)*100:.1f}% | cell acc {sum(ca)/max(1,ct)*100:.1f}% ({ct} cells)")
if __name__ == "__main__":
    if sys.argv[1] == "tab": tab(sys.argv[2:])

def hw(paths):
    """median/mean CER on hw-own-holdout 300 (ids from rb_p1.holdout300; files from r11_eval run (ids 'H:<id>') or rb_p1 hw (plain id))"""
    import rb_p1
    H = {r["id"]: r["target"] for r in rb_p1.holdout300()}
    for p in paths:
        o = {}
        for l in open(p):
            d = json.loads(l); o[d["id"][2:] if d["id"].startswith("H:") else d["id"]] = d
        c = [M.cer(o[i]["text"], H[i]) for i in H if i in o]
        print(f"{os.path.basename(p):22s} n={len(c)} CER med {st.median(c)*100:.1f} mean {st.mean(c)*100:.1f} >50%: {sum(x>.5 for x in c)} <=5%: {sum(x<=.05 for x in c)}")
if __name__ == "__main__" and sys.argv[1] == "hw": hw(sys.argv[2:])
