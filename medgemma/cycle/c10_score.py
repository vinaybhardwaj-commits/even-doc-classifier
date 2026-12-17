"""Round-9: calibrated UNSURE + scorecard on the fixed keys (measure only).
  python -m cycle.r9_score --calib out_r9_calib.jsonl --keys out_r9_keys.jsonl --r9 out_r8.jsonl --r7 out_r7_ehrc.jsonl out_r7_ehbr.jsonl [--unl out_r9_unl.jsonl] --out-dir DIR
Calibration: truth = verified labels of the calib split (cls/calib.jsonl targets: title_rule / continuation / ink only, never masked, never key pages). Confidence = exp(sum of the form_code token log-probs) (conf_seq).
Group = predicted form_code when the calib split has >= MIN_N answered pages of it, else the model's own title status (title_text present = T, else U). Threshold per group = largest coverage with accuracy >= TARGET (0.97); not reachable -> the
threshold at 0.5 of the group's pages is NOT used: an unreachable group gets threshold 1.01 (always UNSURE) when its best accuracy < GIVE_UP, else the best-accuracy point with coverage >= MIN_COV.
Honest check: thresholds fitted on one half of the calib FILES are tested on the other half and reported.
Gate (V, c10): per slice and overall on both keys: acc|answered >= pipeline - 2 pt, untitled acc|answered >= 91%, UNSURE <= 15%, blank recall >= pipeline. Per page type: PROMOTE only if the global gate passes and the type has n >= 5 pooled key pages with acc|ans >= pipeline - 2 pt and UNSURE <= 15%."""
import argparse, collections, json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import calibrate as CAL, common as C, r8_score as S8
TARGET, MIN_N, MIN_COV, GIVE_UP = 0.97, 25, 0.30, 0.80
BC = "BLANK_OR_STRUCK_THROUGH"
def J(p): return {r["id"]: r for r in map(json.loads, open(p)) if r.get("id")}
def gkey(r, counts):
    fc = r.get("form_code")
    return fc if counts.get(fc, 0) >= MIN_N else ("T" if r.get("title_text") else "U")
def fit(cal, truth, metric="conf_seq", target=TARGET):
    rows = [(r[metric], r["form_code"] == truth[i], r) for i, r in cal.items() if i in truth and r.get("form_code") not in (None, "UNSURE") and r.get(metric) is not None]
    counts = collections.Counter(r["form_code"] for _, _, r in rows); by = collections.defaultdict(list)
    for c, y, r in rows: by[gkey(r, counts)].append((c, y))
    th, det = {}, {}
    for g, v in by.items():
        if len(v) < 10: continue
        pts = CAL.curve(v); good = [p for p in pts if p[2] >= target and p[1] * len(v) >= 5]
        if good: p = max(good, key=lambda p: p[1]); th[g] = p[0]; det[g] = dict(n=len(v), thr=p[0], coverage=round(p[1], 3), accuracy=round(p[2], 3), reached=True)
        else:
            ok = [p for p in pts if p[1] >= MIN_COV]; best = max(ok, key=lambda p: p[2]) if ok else None
            if best and best[2] >= GIVE_UP: th[g] = best[0]; det[g] = dict(n=len(v), thr=best[0], coverage=round(best[1], 3), accuracy=round(best[2], 3), reached=False)
            else: th[g] = 1.01; det[g] = dict(n=len(v), thr=1.01, coverage=0.0, accuracy=None, reached=False, note="best accuracy below %.0f%%: always UNSURE" % (GIVE_UP * 100))
    allp = CAL.pick([(c, y) for c, y, _ in rows], target, MIN_COV)
    return dict(groups=th, detail=det, counts=dict(counts), global_thr=allp[0], global_detail=dict(coverage=allp[1], accuracy=allp[2], reached=allp[3]), metric=metric, target=target)
def apply(pred, T):
    out = {}; counts = collections.Counter(T["counts"])
    for i, r in pred.items():
        r = dict(r); c = r.get(T["metric"]); fc = r.get("form_code")
        if fc not in (None, "UNSURE"):
            g = gkey(r, counts); thr = T["groups"].get(g, T["global_thr"])
            if c is None or c < thr: r["raw_form_code"] = fc; r["form_code"] = "UNSURE"
        out[i] = r
    return out
def curve_rows(pred, T, ids, pts=(0.0, 0.5, 0.7, 0.8, 0.9, 0.95, 0.98, 0.99, 0.995)):
    """global confidence cut -> coverage / acc|answered on the given key ids (a diagnostic; the shipped rule is the per-group threshold)"""
    rows = [(pred[i]["conf_seq"], pred[i]["form_code"] == T[i]["truth"]) for i in ids if i in pred and pred[i].get("conf_seq") is not None and pred[i].get("form_code") not in (None, "UNSURE")]
    out = []
    for t in pts:
        a = [y for c, y in rows if c >= t]; out.append((t, len(a) / len(ids) if ids else 0, sum(a) / len(a) if a else 0.0, len(a)))
    return out
def main(a):
    os.makedirs(a.out_dir, exist_ok=True)
    cal = J(a.calib); truth = {}
    for l in open(a.calib_set):
        r = json.loads(l); truth[r["id"]] = json.loads(r["target"])["form_code"]
    # honest check: fit on half of the files, test on the other half
    files = sorted({C.sha(i) for i in cal}); random.Random(9).shuffle(files); half = set(files[:len(files) // 2])
    A = {i: r for i, r in cal.items() if C.sha(i) in half}; Bh = {i: r for i, r in cal.items() if C.sha(i) not in half}
    T1 = fit(A, truth); chk = apply(Bh, T1)
    def acc(d): 
        ans = [i for i, r in d.items() if r.get("form_code") not in (None, "UNSURE") and i in truth]; return (sum(d[i]["form_code"] == truth[i] for i in ans) / len(ans) if ans else 0.0, len(ans) / max(1, len(d)))
    pre = acc(Bh); post = acc(chk); T = fit(cal, truth); json.dump(T, open(a.out_dir + "/thresholds.json", "w"), indent=1)
    keyT = S8.truth(); K = J(a.keys); R8 = J(a.r9); R7 = {}
    for p in a.r7: R7.update(J(p))
    K2 = apply(K, T); json.dump(list(K2.values()), open(a.out_dir + "/keys_calibrated.json", "w"))
    eng = {"c10": lambda i: K.get(i, {}), "c10cal": lambda i: K2.get(i, {}), "r9": lambda i: R8.get(i, {}), "r7": lambda i: R7.get(i, {}), "pipeline": lambda i: dict(form_code=keyT[i]["panel"])}
    srcs = {"c10": K, "c10cal": K2, "r9": R8, "r7": R7}
    have = {e: [i for i in keyT if e == "pipeline" or i in srcs[e]] for e in eng}
    f = lambda s: f"{s['acc_ans']:.1%} / {s['unsure']:.1%} / {s['tp']}/{s['tb']}"
    out = [f"## Calibration (target {TARGET:.0%} answered accuracy; truth = verified labels of the calib split, n={len(cal)} pages)",
           f"Honest check (fit on half the files, test on the other half, n={len(Bh)}): before {pre[0]:.1%} acc|ans at {pre[1]:.1%} coverage -> after {post[0]:.1%} at {post[1]:.1%} coverage.",
           "", "| group | n | threshold | coverage | acc\\|ans | reached |", "|---|---|---|---|---|---|"]
    for g, d in sorted(T["detail"].items(), key=lambda x: -x[1]["n"]): out.append(f"| {g} | {d['n']} | {d['thr']:.4f} | {d['coverage']:.0%} | {'-' if d['accuracy'] is None else format(d['accuracy'], '.1%')} | {d['reached']} |")
    out += ["", "## Slices on the blind keys (acc|answered / UNSURE / blank recall)", "| slice | n | c10 raw | c10 calibrated | r9 | r7 | pipeline |", "|---|---|---|---|---|---|---|"]; sl = {}
    for h in ("EHRC", "EHBR", "both"):
        for t in ("all", "titled", "untitled"):
            ids = [i for i in keyT if (h == "both" or keyT[i]["hosp"] == h) and (t == "all" or keyT[i]["titled"] == (t == "titled"))]
            row = {e: S8.stats([i for i in ids if i in set(have[e])], keyT, eng[e]) for e in eng}; sl[(h, t)] = row
            out.append(f"| {h} {t} | {len(ids)} | {f(row['c10'])} | {f(row['c10cal'])} | {f(row['r9'])} | {f(row['r7'])} | {f(row['pipeline'])} |")
    gate, why = True, []
    for h in ("EHRC", "EHBR", "both"):
        for t in ("all", "titled", "untitled"):
            s = sl[(h, t)]; c, p = s["c10cal"], s["pipeline"]
            if c["n"] < 5: continue
            if c["acc_ans"] < p["acc_ans"] - 0.02: gate = False; why.append(f"{h} {t} acc|ans {c['acc_ans']:.1%} < pipeline {p['acc_ans']:.1%} - 2pt")
            if t == "untitled" and c["acc_ans"] < 0.91: gate = False; why.append(f"{h} untitled acc|ans {c['acc_ans']:.1%} < 91%")
            if c["unsure"] > 0.15: gate = False; why.append(f"{h} {t} UNSURE {c['unsure']:.1%} > 15%")
            if t == "all" and c["tp"] < p["tp"]: gate = False; why.append(f"{h} blank recall {c['tp']}/{c['tb']} < pipeline {p['tp']}")
    out += ["", f"Global gate (c10 calibrated): {'PASS' if gate else 'FAIL'}" + ("" if gate else " - " + "; ".join(why))]
    out += ["", "## Coverage vs accuracy (global confidence cut on the raw c10 answers; both keys)", "| min conf | coverage | acc\\|ans | answered |", "|---|---|---|---|"]
    for lab, ids in (("both", list(keyT)), ("untitled", [i for i in keyT if not keyT[i]["titled"]])):
        out.append(f"| **{lab}** | | | |")
        for t, cv, ac, n in curve_rows(K, keyT, ids): out.append(f"| {t} | {cv:.1%} | {ac:.1%} | {n} |")
    out += ["", "## Per page type (pooled over both keys; truth code)", "| page type | n (EHRC/EHBR) | c10cal acc\\|ans | c10cal UNSURE | r9 | r7 | pipeline | verdict |", "|---|---|---|---|---|---|---|---|"]
    types = collections.Counter(keyT[i]["truth"] for i in keyT); prom = {}
    for ty, _ in sorted(types.items(), key=lambda x: -x[1]):
        ids = [i for i in keyT if keyT[i]["truth"] == ty]; r = {e: S8.stats([i for i in ids if i in set(have[e])], keyT, eng[e]) for e in eng}
        ne = sum(keyT[i]["hosp"] == "EHRC" for i in ids); c, p = r["c10cal"], r["pipeline"]
        ok = gate and len(ids) >= 5 and c["acc_ans"] >= p["acc_ans"] - 0.02 and c["unsure"] <= 0.15 and (ty != BC or c["tp"] >= p["tp"])
        prom[ty] = "PROMOTE" if ok else "KEEP-PANEL"
        out.append(f"| {ty} | {len(ids)} ({ne}/{len(ids) - ne}) | {c['acc_ans']:.0%} | {c['unsure']:.0%} | {r['r9']['acc_ans']:.0%} | {r['r7']['acc_ans']:.0%} | {p['acc_ans']:.0%} | {prom[ty]} |")
    if a.unl and os.path.exists(a.unl):
        U = J(a.unl); U2 = apply(U, T); n = len(U); ans = sum(r.get("form_code") not in (None, "UNSURE") for r in U2.values())
        out += ["", f"## Unlabelled ehbr2 sample (n={n}, no labels, measured only): UNSURE after calibration {1 - ans / n:.1%}; raw UNSURE {sum(r.get('form_code') in (None, 'UNSURE') for r in U.values()) / n:.1%}"]
    s = "\n".join(out); open(a.out_dir + "/score.md", "w").write(s + "\n"); json.dump(prom, open(a.out_dir + "/verdicts.json", "w"), indent=1); print(s)
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--calib", required=True); ap.add_argument("--calib-set", required=True); ap.add_argument("--keys", required=True); ap.add_argument("--r9", required=True); ap.add_argument("--r7", nargs="+", required=True)
    ap.add_argument("--unl"); ap.add_argument("--out-dir", required=True); main(ap.parse_args())
