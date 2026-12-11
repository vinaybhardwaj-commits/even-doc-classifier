"""Decision policy v2 (after Opus review 1). Run from saved logits, CPU only.
Student decides a page only if: page is TITLED (title rule fired), predicted class is a real form (not RARE_*), and calibrated conf >= FLOOR (0.991)
and >= the page's family threshold when that family has a valid lower-bound threshold. Untitled and blank pages always go to the panel.
All thresholds are fitted on DEDUPLICATED val (pages whose image is byte-identical to a train page are dropped); all evaluation is on deduplicated test / blind pages
(full, non-deduplicated numbers are given only as a leakage reference). Precision claims use the Wilson 95% LOWER bound."""
import json, sys, numpy as np
from common import *
from calibrate import softmax, fit_temperature, wilson, load

FLOOR, TARGET, MIN_FAM_N = 0.991, 0.99, 200

def lb(k, n): return wilson(k, n)[0] if n else None

def family_threshold(conf, ok, target=TARGET, min_n=MIN_FAM_N):
    """lowest conf t (at tie-group ends) such that decisions with conf>=t have Wilson LB(precision) >= target and at least min_n decisions; None if none."""
    o = np.argsort(-conf, kind="stable"); cs = conf[o]; c = np.cumsum(ok[o]); best = None
    end = np.append(cs[1:] != cs[:-1], True)
    for i in np.where(end)[0]:
        n = i + 1
        if n >= min_n and lb(int(c[i]), n) >= target: best = float(cs[i])
    return best

def policy(run_dir, out_json=None):
    cl, classes, D = load(run_dir); rare = np.array([c.startswith("RARE_") for c in classes])
    ih = json.load(open(f"{DATA}/ihash.json")); man = {r["key"]: r for r in read_jsonl(f"{DATA}/manifest.jsonl")}
    train_h = {ih[k] for k, r in man.items() if r["split"] == "train"}
    for sp in D: D[sp]["dup"] = np.array([ih[r["key"]] in train_h for r in D[sp]["rows"]]); D[sp]["tit"] = np.array([titled(r["decided_by"]) for r in D[sp]["rows"]])
    dv = ~D["val"]["dup"]; T = fit_temperature(D["val"]["form"][dv], D["val"]["y"][dv])
    res = dict(temperature=round(T, 4), floor=FLOOR, target=TARGET, wilson="95% lower bound",
               dedup=dict({sp: dict(n=len(D[sp]["rows"]), duplicate_of_train=int(D[sp]["dup"].sum())) for sp in D}))
    def pr(sp):
        p = softmax(D[sp]["form"], T); pred = p.argmax(1); return p.max(1), pred, pred == D[sp]["y"], ~rare[pred]
    cv, _, okv, rv = pr("val"); fams = np.array([r["family"] for r in D["val"]["rows"]])
    # predicted-family thresholds: the family of the predicted form (known at inference), fitted on dedup val titled real-form predictions
    pf = lambda sp, pred: np.array([cl_fam.get(classes[i], "OTHER") for i in pred])
    cat = catalogue_family(); cl_fam = {c: cat.get(c, c[5:] if c.startswith("RARE_") else "OTHER") for c in classes}
    _, pv, _, _ = pr("val"); pfam_v = pf("val", pv); fthr = {}; fdiag = {}
    for f in sorted(set(pfam_v)):
        m = dv & D["val"]["tit"] & rv & (pfam_v == f) & (cv >= FLOOR)
        fthr[f] = family_threshold(cv[m], okv[m].astype(float), min_n=MIN_FAM_N) if m.sum() >= MIN_FAM_N else None
        fdiag[f] = dict(val_titled_decisions_at_floor=int(m.sum()), lb_threshold=None if fthr[f] is None else round(fthr[f], 4))
    res["per_family_val"] = fdiag
    def decide(sp):
        conf, pred, ok, real = pr(sp); pfam = pf(sp, pred)
        thr = np.array([max(FLOOR, fthr[f]) if fthr.get(f) else FLOOR for f in pfam])
        return conf, ok, D[sp]["tit"] & real & (conf >= thr)
    def row(m, ok, dec, n_all=None):
        k = int((ok & dec & m).sum()); n = int((dec & m).sum()); N = int(m.sum())
        return dict(n=N, decided=n, coverage=round(n / max(1, N), 4), precision=round(k / n, 4) if n else None, precision_wilson_lb=lb(k, n))
    for sp in ("test", "test_blind"):
        conf, ok, dec = decide(sp); d = D[sp]["dup"]; res[sp] = {}
        subs = {"all": np.ones(len(d), bool), "titled": D[sp]["tit"], "untitled": ~D[sp]["tit"], "blank": np.array([r["blank"] is True for r in D[sp]["rows"]])} if sp == "test" else \
               {"all": np.ones(len(d), bool), **{b: np.array([r["blind"] == b for r in D[sp]["rows"]]) for b in ("blind_rcr", "blind_x")}}
        for name, m in subs.items():
            res[sp][name] = dict(dedup=row(m & ~d, ok, dec), full_incl_leakage=row(m, ok, dec))
    # panel load: share of ALL deduplicated test pages the student does not decide
    conf, ok, dec = decide("test"); m = ~D["test"]["dup"]; res["test_routed_to_panel_share_dedup"] = round(1 - dec[m].mean(), 4)
    res["family_thresholds_applied"] = {f: (round(v, 4) if v else None) for f, v in fthr.items()}
    if out_json: json.dump(res, open(out_json, "w"), indent=1)
    return res

if __name__ == "__main__":
    r = policy(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None); print(json.dumps({k: r[k] for k in r if k not in ("per_family_val",)}, indent=1))
