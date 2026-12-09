import json, sys, collections
f = sys.argv[1]; R = [json.loads(l) for l in open(f)]; ok = [r for r in R if "doc_type" in r]
n = len(ok); t1 = sum(r["doc_type"] == r["label"] for r in ok); t2 = sum(r["label"] in (r["doc_type"], r["second_choice"]) for r in ok)
labs = sorted({r["label"] for r in ok}); f1s = []
per = []
for L in labs:
    tp = sum(r["label"] == L and r["doc_type"] == L for r in ok); fp = sum(r["label"] != L and r["doc_type"] == L for r in ok); fn = sum(r["label"] == L and r["doc_type"] != L for r in ok)
    p = tp / (tp + fp) if tp + fp else 0; rc = tp / (tp + fn) if tp + fn else 0; f = 2 * p * rc / (p + rc) if p + rc else 0
    f1s.append(f); per.append((L, tp + fn, rc, p, f))
print(f"{f}: n={n} errors={len(R)-n} top1={t1/n:.3f} top2={t2/n:.3f} macroF1={sum(f1s)/len(f1s):.3f}")
hi = [r for r in ok if r["confidence"] >= 0.8]; print(f"  conf>=0.8: {len(hi)}/{n} docs, top1={sum(r['doc_type']==r['label'] for r in hi)/max(1,len(hi)):.3f}")
print("  worst classes (label n recall precision F1):")
for L, c, rc, p, fv in sorted(per, key=lambda x: x[4])[:14]: print(f"   {L:36s} {c:3d} {rc:.2f} {p:.2f} {fv:.2f}")
conf = collections.Counter((r["label"], r["doc_type"]) for r in ok if r["doc_type"] != r["label"])
print("  top confusions (true -> predicted):"); [print(f"   {a} -> {b}: {k}") for (a, b), k in conf.most_common(12)]
