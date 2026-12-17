"""Calibrated UNSURE (TRAINING-CYCLE.md, docai-research adoption 1): the model's confidence in its form_code = log-probs of the label tokens (reader called with logprobs=k, see mrd_medgemma.py),
calibrated on a held-out split, with ONE threshold per form-type group (catalogue family of the PREDICTED code) chosen from the risk-coverage curve. Below the threshold the page is UNSURE (-> panel / review).
Pieces: label_conf (tokens -> confidence), split_by_file (calibration / test halves, by FILE), fit_thresholds (risk-coverage per group), apply (-> UNSURE), ece (calibration error), report (accuracy-when-answered at the panel's level).
usage: python -m cycle.calibrate <out_with_conf.jsonl> [--target 0.96] [--min-coverage 0.80]   (rows {id, form_code, conf}; truth = student/data/manifest.jsonl blind_truth)"""
import argparse, collections, json, math, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
def label_conf(text, tok_lps):
    """reply text + reader tok_lps [[token, logprob, {alt: lp}]] -> {conf_seq, conf_first, margin_first, label} or None when the form_code value cannot be located.
    conf_seq = exp(sum of the label tokens' logprobs) (probability of the whole chosen label); conf_first = exp(first label token) (the 'first-token' score); margin_first = first-token logprob minus the best alternative's."""
    if not tok_lps: return None
    pos, toks = 0, []
    for t in tok_lps: toks.append((pos, pos + len(t[0] or ""))); pos += len(t[0] or "")
    full = "".join(t[0] or "" for t in tok_lps); k = full.find('"form_code"')
    if k < 0: return None
    a = full.find('"', full.find(":", k) + 1)
    if a < 0: return None
    b = full.find('"', a + 1)
    if b < 0: return None
    idx = [n for n, (s, e) in enumerate(toks) if e > a + 1 and s < b and (tok_lps[n][0] or "").strip('"') != "" and tok_lps[n][1] is not None]
    if not idx: return None
    lps = [tok_lps[n][1] for n in idx]; alts = {x: v for x, v in (tok_lps[idx[0]][2] or {}).items() if x != tok_lps[idx[0]][0]}
    best_alt = max(alts.values()) if alts else None
    return dict(label=full[a + 1:b], conf_seq=math.exp(sum(lps)), conf_first=math.exp(lps[0]), margin_first=(lps[0] - best_alt) if best_alt is not None else None)
def split_by_file(ids, frac=0.5, seed=8):
    """ids -> (calibration ids, test ids), whole files on one side"""
    files = sorted({C.sha(i) for i in ids}); random.Random(seed).shuffle(files); cal = set(files[:int(len(files) * frac)])
    return [i for i in ids if C.sha(i) in cal], [i for i in ids if C.sha(i) not in cal]
def curve(rows):
    """rows [(conf, correct)] -> risk-coverage points [(threshold, coverage, accuracy)] answering everything with conf >= threshold"""
    r = sorted(rows, key=lambda x: -x[0]); out = []; ok = 0
    for n, (c, y) in enumerate(r, 1):
        ok += y
        if n == len(r) or r[n][0] < c: out.append((c, n / len(r), ok / n))
    return out
def pick(rows, target, min_cov):
    """largest coverage whose accuracy >= target (and coverage >= min_cov when reachable): -> (threshold, coverage, accuracy, reached). Not reachable -> the threshold for min_cov coverage, reached False."""
    pts = curve(rows)
    if not pts: return (1.0, 0.0, 0.0, False)
    good = [p for p in pts if p[2] >= target]
    if good:
        p = max(good, key=lambda p: p[1]); return (p[0], p[1], p[2], True)    # best coverage at the target (a coverage below min_cov shows as a high UNSURE rate in the report)
    p = min((q for q in pts if q[1] >= min_cov), key=lambda q: -q[0], default=pts[-1]) if any(q[1] >= min_cov for q in pts) else pts[-1]
    return (p[0], p[1], p[2], False)
def fit_thresholds(cal, truth, group_of, target=0.96, min_cov=0.80, min_n=30, metric="conf_seq"):
    """cal {id: {form_code, conf_*}}, truth {id: code} -> {"global": t, groups: {group: t}, detail}; groups with fewer than min_n calibration pages use the global threshold"""
    rows = [(r[metric], r["form_code"] == truth[i], group_of(r["form_code"])) for i, r in cal.items() if i in truth and r.get("form_code") not in (None, "UNSURE") and r.get(metric) is not None]
    g = pick([(c, y) for c, y, _ in rows], target, min_cov); by = collections.defaultdict(list)
    for c, y, gr in rows: by[gr].append((c, y))
    th = {"global": g[0], "groups": {}, "detail": {"global": dict(n=len(rows), coverage=g[1], accuracy=g[2], reached=g[3])}, "metric": metric, "target": target}
    for gr, v in by.items():
        if len(v) < min_n: continue
        p = pick(v, target, min_cov); th["groups"][gr] = p[0]; th["detail"][gr] = dict(n=len(v), coverage=p[1], accuracy=p[2], reached=p[3])
    return th
def apply(pred, th, group_of):
    """-> {id: row with form_code UNSURE when below the group's threshold}; a row without confidence stays as it is (no basis to abstain)"""
    out = {}
    for i, r in pred.items():
        r = dict(r); c = r.get(th["metric"]); fc = r.get("form_code")
        if c is not None and fc not in (None, "UNSURE") and c < th["groups"].get(group_of(fc), th["global"]): r["raw_form_code"] = fc; r["form_code"] = "UNSURE"
        out[i] = r
    return out
def ece(rows, bins=10):
    """rows [(conf, correct)] -> expected calibration error"""
    b = collections.defaultdict(list)
    for c, y in rows: b[min(int(c * bins), bins - 1)].append((c, y))
    n = len(rows); return sum(len(v) / n * abs(sum(c for c, _ in v) / len(v) - sum(y for _, y in v) / len(v)) for v in b.values()) if n else 0.0
def family_map(rcr=C.RCR):
    """predicted code -> catalogue family (form-type group), from the manifest labels"""
    m = {}
    for d in C.J(f"{rcr}/student/data/manifest.jsonl"):
        if d.get("form_code") and d.get("family"): m.setdefault(d["form_code"], d["family"])
    return m
if __name__ == "__main__":
    from cycle import scorecard as SC
    ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("--target", type=float, default=0.96); ap.add_argument("--min-coverage", type=float, default=0.80); ap.add_argument("--metric", default="conf_seq"); ap.add_argument("--save"); a = ap.parse_args()
    T = SC.load_truth(); P = {r["id"]: r for r in C.J(a.out)}; ids = [i for i in P if i in T]; fam = family_map(); G = lambda fc: fam.get(fc, "OTHER")
    cal, test = split_by_file(ids); tr = {i: T[i]["blind_truth"] for i in ids}
    th = fit_thresholds({i: P[i] for i in cal}, tr, G, a.target, a.min_coverage, metric=a.metric); after = apply({i: P[i] for i in test}, th, G)
    raw = SC.score({i: P[i] for i in test}, T, test); cal_sc = SC.score(after, T, test)
    print(f"calibration pages {len(cal)}, test pages {len(test)}, ECE(test) {ece([(P[i][a.metric], P[i]['form_code'] == tr[i]) for i in test if P[i].get(a.metric) is not None]):.3f}")
    for s in ("all", "untitled", "title_rule"):
        if s in raw: print(f"{s:12s} raw acc|ans {raw[s]['acc_answered']:.1%} UNSURE {raw[s]['unsure']:.1%}  ->  calibrated acc|ans {cal_sc[s]['acc_answered']:.1%} UNSURE {cal_sc[s]['unsure']:.1%}")
    if a.save: json.dump(th, open(a.save, "w"), indent=1)
