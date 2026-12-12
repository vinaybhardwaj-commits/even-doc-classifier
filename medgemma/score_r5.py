"""Score page_v1 outputs (or our pipeline labels) against the blind lane keys. usage: score_r5.py [pipeline | <model_out.jsonl>]
pipeline = our existing labels (run6/xl/ehbr + identity files) vs the blind key -> the baseline the model must beat."""
import os, sys, json, re, collections
R = os.path.expanduser("~/rcr")
def J(p):
    for l in open(p, errors="ignore"):
        l = l.strip()
        if l.startswith("{"):
            try: yield json.loads(l)
            except Exception: pass
norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())
def key(n): return {r["page_id"]: r for r in J(f"{R}/teach/out_{n}.jsonl")}
ours = json.load(open(R + "/medgemma/r4/blind_keys_r5_OURS_do_not_show_lanes.json"))
def score(pred, K, name):
    n = fc = bn = bt = btp = 0; idn = collections.Counter(); idt = collections.Counter()
    for i, k in K.items():
        p = pred.get(i)
        if p is None: continue
        n += 1; fc += (p.get("form_code") == k.get("form_code"))
        if "blank" in k and p.get("blank") is not None:
            bn += 1
            if k["blank"]: bt += 1; btp += bool(p["blank"])
        ki, pi = k.get("identity") or {}, p.get("identity") or {}
        for f in ("uhid", "ip_no", "patient_name"):
            if ki.get(f):
                idt[f] += 1; idn[f] += norm(pi.get(f)) == norm(ki.get(f)) if f != "patient_name" else (norm(pi.get(f)) == norm(ki.get(f)) or (norm(ki[f]) in norm(pi.get(f)) and len(norm(ki[f])) > 3))
    print(f"{name}: n={n} form_acc={fc/max(n,1):.3f} blank_recall={btp}/{bt} " + " ".join(f"{f}={idn[f]}/{idt[f]}" for f in idt))
for tag, n in (("EHRC key2", "18"), ("EHBR key", "19")):
    K = key(n)
    if sys.argv[1] == "pipeline": score({i: dict(form_code=v["form_code"], blank=v.get("blank")) for i, v in ours.items()}, K, f"pipeline vs blind {tag}")
    else: score({r["id"]: r for r in J(sys.argv[1])}, K, f"model vs blind {tag}")
