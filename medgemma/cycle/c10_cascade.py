"""C10 step 5 (CPU only, saved outputs): re-calibrate at a lower target and CASCADE with the pipeline. Thresholds are fitted on the CALIB split only (c10_score.fit); the keys are never used to choose them.
Cascade: C10 answers when confident; every C10-UNSURE page takes the pipeline label.
python -m cycle.c10_cascade --calib out_c10_calib.jsonl --calib-set cls/calib.jsonl --keys out_c10_keys.jsonl --out-md step5.md"""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import c10_score as S, r8_score as S8
def main(a):
    cal = S.J(a.calib); K = S.J(a.keys); truth = {}
    for l in open(a.calib_set):
        r = json.loads(l); truth[r["id"]] = json.loads(r["target"])["form_code"]
    keyT = S8.truth(); out = []
    f = lambda s: f"{s['acc_ans']:.1%} / {s['unsure']:.1%} / {s['tp']}/{s['tb']}"
    for tg in (0.97, 0.95):
        T = S.fit(cal, truth, target=tg); K2 = S.apply(K, T)
        pip = lambda i: dict(form_code=keyT[i]["panel"])
        def casc(i):
            r = K2.get(i, {})
            return r if r.get("form_code") not in (None, "UNSURE") else pip(i)
        out += [f"### Target {tg:.0%} (thresholds from the calib split, n={len(cal)}; global fallback {T['global_thr']:.3f})", "| slice | n | C10 calibrated (acc\\|ans / UNSURE / blank recall) | cascade C10+pipeline (acc / blank recall) | pipeline alone (acc / blank recall) | cascade vs pipeline |", "|---|---|---|---|---|---|"]
        for h in ("EHRC", "EHBR", "both"):
            for t in ("all", "titled", "untitled"):
                ids = [i for i in keyT if (h == "both" or keyT[i]["hosp"] == h) and (t == "all" or keyT[i]["titled"] == (t == "titled")) and i in K]
                c, cs, p = S8.stats(ids, keyT, lambda i: K2.get(i, {})), S8.stats(ids, keyT, casc), S8.stats(ids, keyT, pip)
                out.append(f"| {h} {t} | {len(ids)} | {f(c)} | {cs['acc_all']:.1%} / {cs['tp']}/{cs['tb']} | {p['acc_all']:.1%} / {p['tp']}/{p['tb']} | {100 * (cs['acc_all'] - p['acc_all']):+.1f} pt ({cs['correct'] - p['correct']:+d} pages) |")
        out.append("")
    s = "\n".join(out); open(a.out_md, "w").write(s + "\n"); print(s)
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--calib", required=True); ap.add_argument("--calib-set", required=True); ap.add_argument("--keys", required=True); ap.add_argument("--out-md", required=True); main(ap.parse_args())
