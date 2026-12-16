"""(c2) Classifier eval scorecard + promotion gate (TRAINING-CYCLE.md): per slice (all / hospital / page family / title-rule vs untitled) accuracy-when-answered, UNSURE rate, accuracy with UNSURE as wrong,
blank recall/precision, against the blind Opus truth. Promotion of a candidate over `previous` (and the panel): per slice, acc-when-answered >= panel, UNSURE <= 20%, and no drop of more than 1 point vs previous.
Truth = student/data/manifest.jsonl blind_truth (only pages a model was run on are scored). Slices with fewer than --min-n pages are reported but cannot promote or block (too noisy).
Slices also include script:<english|kannada|bilingual> when the truth row carries `script` (e.g. the clean EHBR v2 key). --thresholds t.json applies calibrated UNSURE (cycle.calibrate) before scoring.
usage: python -m cycle.scorecard <candidate_out.jsonl> [--thresholds t.json] [--previous prev_out.jsonl] [--panel] [--min-n 20]    (out files: {id, form_code, blank})"""
import argparse, collections, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
def load_truth(rcr=C.RCR):
    return {d["key"]: d for d in C.J(f"{rcr}/student/data/manifest.jsonl") if d.get("blind") and d.get("blind_truth")}
def slices(d):
    s = ["all", "hospital:" + str(d.get("src")), "family:" + str(d.get("family"))]; (s.append("script:" + str(d["script"])) if d.get("script") else None); s.append("title_rule" if str(d.get("decided_by")).startswith("title_rule") else "untitled")
    return s
def score(pred, truth, ids=None):
    """-> {slice: stats}; pred {id: {form_code, blank}}"""
    ids = [i for i in (ids or truth) if i in pred]; acc = collections.defaultdict(lambda: collections.Counter())
    for i in ids:
        d = truth[i]; p = pred[i]; fc = p.get("form_code"); ans = fc not in (None, "UNSURE"); tb = d["blind_truth"] == "BLANK_OR_STRUCK_THROUGH"; pb = fc == "BLANK_OR_STRUCK_THROUGH" or p.get("blank") is True
        for s in slices(d):
            c = acc[s]; c["n"] += 1; c["answered"] += ans; c["correct"] += ans and fc == d["blind_truth"]; c["true_blank"] += tb; c["pred_blank"] += pb; c["blank_tp"] += tb and pb
    out = {}
    for s, c in acc.items():
        out[s] = dict(n=c["n"], acc_all=c["correct"] / c["n"], answered=c["answered"] / c["n"], unsure=1 - c["answered"] / c["n"], acc_answered=c["correct"] / max(c["answered"], 1),
                      blank_recall=(c["blank_tp"], c["true_blank"]), blank_precision=(c["blank_tp"], c["pred_blank"]))
    return out
def promote(cand, prev, panel, min_n=20, unsure_max=0.20, drop_pt=0.01):
    """-> (ok, [per-slice verdict lines]). prev/panel may be None (first version / no panel column)."""
    ok = True; lines = []
    for s, c in sorted(cand.items()):
        if c["n"] < min_n: lines.append(f"{s}: n={c['n']} < {min_n}, not gated"); continue
        bad = []
        if panel and s in panel and c["acc_answered"] < panel[s]["acc_answered"]: bad.append(f"acc-when-answered {c['acc_answered']:.1%} < panel {panel[s]['acc_answered']:.1%}")
        if c["unsure"] > unsure_max: bad.append(f"UNSURE {c['unsure']:.1%} > {unsure_max:.0%}")
        if prev and s in prev and prev[s]["acc_answered"] - c["acc_answered"] > drop_pt + 1e-9: bad.append(f"dropped {100 * (prev[s]['acc_answered'] - c['acc_answered']):.1f} pt vs previous")
        lines.append(f"{s}: n={c['n']} acc|ans {c['acc_answered']:.1%} UNSURE {c['unsure']:.1%} -> " + ("; ".join(bad) if bad else "ok")); ok &= not bad
    return ok, lines
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cand"); ap.add_argument("--previous"); ap.add_argument("--panel", action="store_true"); ap.add_argument("--min-n", type=int, default=20); ap.add_argument("--thresholds"); a = ap.parse_args()
    T = load_truth(); P = lambda p: {r["id"]: r for r in C.J(p)}; cand = P(a.cand)
    if a.thresholds:
        from cycle import calibrate as CAL; fam = CAL.family_map(); cand = CAL.apply(cand, json.load(open(a.thresholds)), lambda fc: fam.get(fc, 'OTHER'))
    ids = [i for i in T if i in cand]
    sc = score(cand, T, ids); prev = score(P(a.previous), T, ids) if a.previous else None; panel = score({k: dict(form_code=d["form_code"]) for k, d in T.items()}, T, ids) if a.panel else None
    for s, c in sorted(sc.items()): print(f"{s:28s} n={c['n']:3d} acc|answered {c['acc_answered']:.1%} UNSURE {c['unsure']:.1%} acc(all) {c['acc_all']:.1%} blank R {c['blank_recall'][0]}/{c['blank_recall'][1]} P {c['blank_precision'][0]}/{c['blank_precision'][1]}")
    ok, lines = promote(sc, prev, panel, a.min_n); print("\n".join(lines)); print("PROMOTE" if ok else "KEEP PREVIOUS")
