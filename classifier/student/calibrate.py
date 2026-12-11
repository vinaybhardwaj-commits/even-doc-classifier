"""Temperature scaling + accuracy/coverage report from saved logits (CPU only, deterministic).
Usage: calibrate.py <run_dir> [out.json]   (run_dir holds classes.json and logits_{val,test,test_blind}.npz; manifest from DATA)
A prediction is a DECISION only if the predicted class is a real form (not RARE_<family>) and confidence >= threshold.
Precision = correct decisions / decisions; coverage = decisions / all pages in the subset (rare-form and wrong-class pages count against coverage)."""
import json, sys, numpy as np, collections
from common import *

def softmax(z, T=1.0):
    z = z / T; z = z - z.max(1, keepdims=True); e = np.exp(z); return e / e.sum(1, keepdims=True)

def fit_temperature(logits, y):
    best = (1e18, 1.0)
    for T in np.exp(np.linspace(np.log(0.3), np.log(8), 400)):
        p = softmax(logits, T); nll = -np.log(p[np.arange(len(y)), y] + 1e-12).mean()
        if nll < best[0]: best = (nll, float(T))
    return best[1]

def threshold_for(conf, correct, target, min_n=30):
    """lowest confidence t such that decisions with conf >= t have precision >= target (largest such prefix); None if never."""
    o = np.argsort(-conf, kind="stable"); cs = conf[o]; c = np.cumsum(correct[o]); k = np.arange(1, len(o) + 1)
    end = np.append(cs[1:] != cs[:-1], True)   # a threshold admits whole tie groups: only prefixes ending at a group end are valid
    ok = np.where((c / k >= target) & (k >= min_n) & end)[0]
    return None if len(ok) == 0 else float(cs[ok[-1]])

def wilson(k, n, z=1.96):
    if n == 0: return (None, None)
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d; return (round(c - h, 4), round(c + h, 4))

def stats(conf, ok, dec, t):
    """coverage/precision at threshold t over a subset. ok: pred==truth; dec: pred is a real form."""
    if t is None: return dict(threshold=None, n=int(len(conf)), decided=0, coverage=0.0, precision=None)
    m = dec & (conf >= t); n = int(m.sum()); k = int(ok[m].sum())
    return dict(threshold=round(t, 4), n=int(len(conf)), decided=n, coverage=round(n / max(1, len(conf)), 4),
                precision=round(k / n, 4) if n else None, ci95=wilson(k, n))

def load(run):
    cl = json.load(open(f"{run}/classes.json")); classes = cl["classes"]; ci = {c: i for i, c in enumerate(classes)}
    man = {r["key"]: r for r in read_jsonl(f"{DATA}/manifest.jsonl")}; out = {}; fam = catalogue_family()
    for sp in ("val", "test", "test_blind"):
        z = np.load(f"{run}/logits_{sp}.npz"); rs = [man[k] for k in z["keys"]]
        def to_class(f):   # forms never seen in labels (key-only) map to their family's RARE class, else to no class (-1, never correct)
            c = cl["f2c"].get(f) or f"RARE_{fam.get(f)}"; return ci.get(c, -1)
        truth = np.array([to_class(r["blind_truth"] if (sp == "test_blind" and r["blind_truth"]) else r["form_code"]) for r in rs])
        out[sp] = dict(rows=rs, form=z["form"], l1=z["l1"], y=truth)
    return cl, classes, out

def run(run_dir, out_json=None):
    cl, classes, D = load(run_dir); rare = np.array([c.startswith("RARE_") for c in classes])
    T = fit_temperature(D["val"]["form"], D["val"]["y"]); res = dict(temperature=round(T, 4), classes=len(classes), rare_classes=int(rare.sum()))
    def prep(sp):
        d = D[sp]; p = softmax(d["form"], T); pred = p.argmax(1); return p.max(1), pred, pred == d["y"], ~rare[pred]
    cv, pv, okv, dv = prep("val"); thr = {tg: threshold_for(cv[dv], okv[dv].astype(float), tg) for tg in (0.97, 0.99)}
    untv = np.array([not titled(r["decided_by"]) for r in D["val"]["rows"]]); m = dv & untv
    thr_u = {tg: threshold_for(cv[m], okv[m].astype(float), tg, min_n=20) for tg in (0.97, 0.99)}   # stricter: chosen on untitled val pages only
    res["thresholds_from_val_untitled"] = {str(k): (None if v is None else round(v, 4)) for k, v in thr_u.items()}; res["val_untitled_n"] = int(untv.sum())
    # val-chosen thresholds, but thresholds are over decided pages only -> recompute against the decided subset
    res["thresholds_from_val"] = {str(k): (None if v is None else round(v, 4)) for k, v in thr.items()}
    def subsets(sp):
        d = D[sp]; rs = d["rows"]; S = {"all": np.ones(len(rs), bool)}
        if sp == "test":
            tit = np.array([titled(r["decided_by"]) for r in rs]); S["titled"] = tit; S["untitled"] = ~tit
            S["blank"] = np.array([r["blank"] is True for r in rs])
        else:
            for b in ("blind_rcr", "blind_x"): S[b] = np.array([r["blind"] == b for r in rs])
        return S
    for sp in ("test", "test_blind"):
        conf, pred, ok, dec = prep(sp); S = subsets(sp); res[sp] = {}
        for name, m in S.items():
            if m.sum() == 0: continue
            e = dict(n=int(m.sum()), top1_acc=round(float(ok[m].mean()), 4), accuracy_on_real_form_preds=round(float(ok[m & dec].mean()), 4) if (m & dec).any() else None)
            for tg in (0.97, 0.99):
                e[f"at_{tg}_valthr"] = stats(conf[m], ok[m], dec[m], thr[tg])
                tt = threshold_for(conf[m & dec], ok[m & dec].astype(float), tg, min_n=20)   # oracle threshold on this subset, for reference only
                e[f"at_{tg}_untitledthr"] = stats(conf[m], ok[m], dec[m], thr_u[tg])
                e[f"at_{tg}_oracle"] = stats(conf[m], ok[m], dec[m], tt)
            curve = []
            for t in (0.5, 0.7, 0.8, 0.9, 0.95, 0.98, 0.99, 0.995, 0.999):
                s = stats(conf[m], ok[m], dec[m], t); curve.append(dict(t=t, coverage=s["coverage"], precision=s["precision"]))
            e["curve"] = curve; res[sp][name] = e
    # per family accuracy (true family), per L1 on test
    cat = catalogue_family(); d = D["test"]; conf, pred, ok, dec = prep("test"); fam = collections.defaultdict(lambda: [0, 0, 0])
    for r, o, de, c in zip(d["rows"], ok, dec, conf):
        f = fam[r["family"]]; f[0] += 1; f[1] += int(o); f[2] += int(de and o and c >= (thr[0.97] or 2))
    res["per_family_test"] = {k: dict(n=v[0], top1_acc=round(v[1] / v[0], 4), coverage_correct_at_0p97=round(v[2] / v[0], 4)) for k, v in sorted(fam.items(), key=lambda kv: -kv[1][0])}
    l1p = D["test"]["l1"].argmax(1); l1y = np.array([cl["l1"].index(r["l1"]) if r["l1"] in cl["l1"] else -1 for r in D["test"]["rows"]])
    res["l1_acc_test"] = round(float((l1p == l1y).mean()), 4)
    if out_json: json.dump(res, open(out_json, "w"), indent=1)
    return res

if __name__ == "__main__":
    r = run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None); print(json.dumps(r, indent=1)[:6000])
