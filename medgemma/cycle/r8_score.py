"""Round-8 scoring on the fixed keys (measure only). Truth: EHRC blind_rcr 200 (manifest blind_truth), EHBR v2 200 (ehbr_blind_v2_key.jsonl via order.json).
Engines: r8 / r7 (out files in ~/rcr/medgemma/r8eval/ or r5/) vs panel+pipeline (classify/pages.jsonl label = what the 7-model panel + title rule decided; same artifact as manifest form_code).
usage: python -m cycle.r8_score <r8_out.jsonl> <r7_ehrc_out.jsonl> <r7_ehbr_out.jsonl> [--md out.md]
Per slice (hospital x titled/untitled) and per page type (truth code): acc|answered, UNSURE, blank recall. Page-type verdict: PROMOTE only if the r8 slice gates pass for the hospitals
(untitled acc|answered >= panel, UNSURE <= 20%, blank recall >= panel, no >1 pt drop vs r7 on any slice with n >= 20) AND the type itself has n >= 5 pooled pages with r8 acc|answered >= panel. Else KEEP-PANEL."""
import json, os, sys, collections
RCR = os.path.expanduser("~/rcr"); BC = "BLANK_OR_STRUCK_THROUGH"
def J(p): return {r["id"]: r for r in map(json.loads, open(p)) if r.get("id")}
def truth():
    T = {}
    for d in map(json.loads, open(RCR + "/student/data/manifest.jsonl")):
        if d.get("blind") == "blind_rcr" and d.get("blind_truth"): T[d["key"]] = dict(hosp="EHRC", truth=d["blind_truth"], panel=d["form_code"], titled=str(d.get("decided_by")).startswith("title_rule"))
    order = json.load(open(RCR + "/medgemma/exclusion/ehbr_blind_v2_order.json")); P = {}
    for l in open(RCR + "/run-ehrc-v6/classify/pages.jsonl"):
        d = json.loads(l); P[f"{d['sha256']}_{int(d['page']):04d}"] = d
    for k in map(json.loads, open(RCR + "/medgemma/exclusion/ehbr_blind_v2_key.jsonl")):
        pid = order.get(k["q"]); p = P.get(pid)
        if pid and p and k.get("form_code") not in (None, "UNSURE"): T[pid] = dict(hosp="EHBR", truth=k["form_code"], panel=p["form_code"], titled=str(p.get("decided_by")).startswith("title_rule"))
    return T
def stats(ids, T, pred):
    n = len(ids); a = c = tb = pb = tp = 0
    for i in ids:
        t = T[i]; p = pred(i); fc = p.get("form_code"); ans = fc not in (None, "UNSURE"); a += ans; c += ans and fc == t["truth"]
        isb = t["truth"] == BC; pbk = fc == BC or p.get("blank") is True; tb += isb; pb += pbk; tp += isb and pbk
    return dict(n=n, answered=a, correct=c, acc_ans=c / a if a else 0.0, unsure=1 - a / n if n else 0.0, acc_all=c / n if n else 0.0, tb=tb, tp=tp, pb=pb)
def main(r8p, r7e, r7b, md=None):
    T = truth(); R8 = J(r8p); R7 = {**J(r7e), **J(r7b)}
    eng = {"r8": lambda i: R8.get(i, {}), "r7": lambda i: R7.get(i, {}), "panel": lambda i: dict(form_code=T[i]["panel"])}
    have = {e: [i for i in T if (e == "panel" or i in (R8 if e == "r8" else R7))] for e in eng}
    out = ["## Slices (acc|answered / UNSURE / blank recall)", "| slice | n | r8 | r7 | panel/pipeline |", "|---|---|---|---|---|"]; sl = {}
    for h in ("EHRC", "EHBR", "both"):
        for t in ("all", "titled", "untitled"):
            ids = [i for i in T if (h == "both" or T[i]["hosp"] == h) and (t == "all" or (T[i]["titled"] == (t == "titled")))]
            row = {e: stats([i for i in ids if i in set(have[e])], T, eng[e]) for e in eng}; sl[(h, t)] = row
            f = lambda s: f"{s['acc_ans']:.1%} / {s['unsure']:.1%} / {s['tp']}/{s['tb']} (n={s['n']})"
            out.append(f"| {h} {t} | {len(ids)} | {f(row['r8'])} | {f(row['r7'])} | {f(row['panel'])} |")
    gate = True; why = []
    for h in ("EHRC", "EHBR"):
        u, a, al = sl[(h, "untitled")], sl[(h, "all")], sl[(h, "all")]
        if u["r8"]["n"] >= 5 and u["r8"]["acc_ans"] < u["panel"]["acc_ans"]: gate = False; why.append(f"{h} untitled acc|ans {u['r8']['acc_ans']:.1%} < panel {u['panel']['acc_ans']:.1%}")
        if al["r8"]["unsure"] > 0.20: gate = False; why.append(f"{h} UNSURE {al['r8']['unsure']:.1%} > 20%")
        if al["r8"]["tp"] < al["panel"]["tp"]: gate = False; why.append(f"{h} blank recall {al['r8']['tp']}/{al['r8']['tb']} < panel {al['panel']['tp']}")
        for t in ("all", "titled", "untitled"):
            s = sl[(h, t)]
            if s["r8"]["n"] >= 20 and s["r7"]["n"] and s["r7"]["acc_ans"] - s["r8"]["acc_ans"] > 0.01 + 1e-9: gate = False; why.append(f"{h} {t} dropped {100 * (s['r7']['acc_ans'] - s['r8']['acc_ans']):.1f} pt vs r7")
    out += ["", f"Global gates (both hospitals): {'PASS' if gate else 'FAIL'}" + ("" if gate else " - " + "; ".join(why)), "", "## Per page type (pooled over both keys; truth code)", "| page type | n (EHRC/EHBR) | r8 acc\\|ans | r7 | panel | r8 UNSURE | verdict |", "|---|---|---|---|---|---|---|"]
    types = collections.Counter(T[i]["truth"] for i in T); prom = {}
    for ty, _ in sorted(types.items(), key=lambda x: -x[1]):
        ids = [i for i in T if T[i]["truth"] == ty]; r = {e: stats([i for i in ids if i in set(have[e])], T, eng[e]) for e in eng}
        ne = sum(T[i]["hosp"] == "EHRC" for i in ids); ok = gate and len(ids) >= 5 and r["r8"]["acc_ans"] >= r["panel"]["acc_ans"] and r["r8"]["unsure"] <= 0.20
        v = "PROMOTE" if ok else "KEEP-PANEL"; prom[ty] = v
        out.append(f"| {ty} | {len(ids)} ({ne}/{len(ids) - ne}) | {r['r8']['acc_ans']:.0%} | {r['r7']['acc_ans']:.0%} | {r['panel']['acc_ans']:.0%} | {r['r8']['unsure']:.0%} | {v} |")
    s = "\n".join(out); print(s)
    if md: open(md, "w").write(s + "\n")
    return gate, prom
if __name__ == "__main__":
    a = sys.argv[1:]; md = a[a.index("--md") + 1] if "--md" in a else None; main(a[0], a[1], a[2], md)
