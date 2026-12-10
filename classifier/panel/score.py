import json, glob, itertools, os
GOLD = {"BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD"}
gold = {json.loads(l)["id"]: json.loads(l)["form_code"] in GOLD for l in open("../data/gold2_opus.jsonl")}
P = {}
for f in sorted(glob.glob("*.jsonl")):
    n = f[:-6]; P[n] = {}
    for l in open(f):
        r = json.loads(l)
        if "error" not in r: P[n][r["id"]] = r["blank"] or r["struck"]
def sc(pred):
    tp = sum(pred.get(i, False) and g for i, g in gold.items()); fp = sum(pred.get(i, False) and not g for i, g in gold.items())
    fn = sum((not pred.get(i, False)) and g for i, g in gold.items())
    return tp, fp, fn, tp/max(tp+fp,1), tp/max(tp+fn,1)
print("model      n   tp fp fn  prec  recall")
for n, p in P.items():
    tp, fp, fn, pr, rc = sc(p); print(f"{n:9s} {len(p):4d} {tp:3d} {fp:2d} {fn:2d}  {pr:.2f}  {rc:.2f}")
names = [n for n in P if len(P[n]) >= 195]
best = []
for k in (3, 5, 7):
    for combo in itertools.combinations(names, k):
        for need in range(1, k + 1):
            pred = {i: sum(P[m].get(i, False) for m in combo) >= need for i in gold}
            tp, fp, fn, pr, rc = sc(pred); f1 = 2*pr*rc/max(pr+rc,1e-9)
            best.append((f1, rc, pr, k, need, combo, tp, fp, fn))
best.sort(reverse=True)
print("\nbest panels (F1, recall, precision, size, votes needed, members, tp fp fn)")
for b in best[:8]: print(f"{b[0]:.2f} {b[1]:.2f} {b[2]:.2f} k={b[3]} need={b[4]} {'+'.join(b[5])} {b[6]} {b[7]} {b[8]}")
allm = {i: sum(P[m].get(i, False) for m in names) for i in gold}
for need in range(1, len(names)+1):
    tp, fp, fn, pr, rc = sc({i: v >= need for i, v in allm.items()})
    print(f"all {len(names)} models, >= {need} votes: tp {tp} fp {fp} fn {fn} prec {pr:.2f} recall {rc:.2f}")
