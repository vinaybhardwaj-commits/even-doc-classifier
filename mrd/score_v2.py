"""Score v2 page predictions against vendor labels at document level; compare with v1.
(a) first-page type == label; (b) label appears among page types. Page type = flash reading (a); agree = flash == flash-lite."""
import json, sys, collections, os
import v2_common as c
f = sys.argv[1] if len(sys.argv) > 1 else f"{c.H}/dataset/pred_v2_pages.jsonl"
last = {}
for l in open(f):
    d = json.loads(l); last[d["sha256"]] = d
test = {t["sha256"]: t for t in c.test_rows()}
R = [d for d in last.values() if d.get("page_preds") and d["page_preds"][0]["a"] and d["sha256"] in test]
bad = len(last) - len(R)
nerr = sum(len(d.get("errors", [])) for d in last.values())
N = len(R); first = [d["page_preds"][0]["a"] for d in R]
t1 = sum(p == d["label"] for p, d in zip(first, R))
contain = sum(any(x["a"] == d["label"] or x["b"] == d["label"] for x in d["page_preds"]) for d in R)
contain_a = sum(any(x["a"] == d["label"] for x in d["page_preds"]) for d in R)
maj = [collections.Counter(x["a"] for x in d["page_preds"] if x["a"]).most_common(1)[0][0] for d in R]
tmaj = sum(p == d["label"] for p, d in zip(maj, R))
allp = [x for d in R for x in d["page_preds"] if x["a"] and x["b"]]
agree_rate = sum(x["agree"] for x in allp) / len(allp)
fa = [d for d in R if d["page_preds"][0]["agree"]]
fa_acc = sum(d["page_preds"][0]["a"] == d["label"] for d in fa) / max(1, len(fa))
alla = [d for d in R if all(x["agree"] for x in d["page_preds"])]
alla_acc = sum(d["page_preds"][0]["a"] == d["label"] for d in alla) / max(1, len(alla))
labs = sorted({d["label"] for d in R}); per = []; f1s = []
for L in labs:
    tp = sum(d["label"] == L and p == L for p, d in zip(first, R)); fp = sum(d["label"] != L and p == L for p, d in zip(first, R)); fn = sum(d["label"] == L and p != L for p, d in zip(first, R))
    pr = tp / (tp + fp) if tp + fp else 0; rc = tp / (tp + fn) if tp + fn else 0; fv = 2 * pr * rc / (pr + rc) if pr + rc else 0
    f1s.append(fv); per.append((L, tp + fn, rc, pr, fv))
# v1 on same docs
v1 = {t["sha256"]: t for t in c.test_rows()}
v1ok = [v1[d["sha256"]] for d in R]
v1t1 = sum(x["doc_type"] == x["label"] for x in v1ok) / N
v1f = []
for L in labs:
    tp = sum(x["label"] == L and x["doc_type"] == L for x in v1ok); fp = sum(x["label"] != L and x["doc_type"] == L for x in v1ok); fn = sum(x["label"] == L and x["doc_type"] != L for x in v1ok)
    pr = tp / (tp + fp) if tp + fp else 0; rc = tp / (tp + fn) if tp + fn else 0; v1f.append(2 * pr * rc / (pr + rc) if pr + rc else 0)
print(f"docs scored {N} (unscored {bad}), chunk-level error messages {nerr}, pages {sum(len(d['page_preds']) for d in R)}, types {len(labs)}")
print(f"v1  first-3-pages doc type : top1 {v1t1:.3f}  macroF1 {sum(v1f)/len(v1f):.3f}  (published: 0.782 / 0.78 / top2 0.868)")
print(f"v2a first-page type == label: top1 {t1/N:.3f}  macroF1 {sum(f1s)/len(f1s):.3f}")
print(f"v2b label among page types : containment {contain/N:.3f} (flash only {contain_a/N:.3f})")
print(f"v2  majority page type == label: {tmaj/N:.3f}")
print(f"page agreement rate (flash vs lite): {agree_rate:.3f} over {len(allp)} pages")
print(f"first page agreed: {len(fa)}/{N} docs, top1 on those {fa_acc:.3f}")
print(f"all pages agreed : {len(alla)}/{N} docs, first-page top1 on those {alla_acc:.3f}")
print("worst 10 types by F1 (label n recall precision F1):")
for L, n, rc, pr, fv in sorted(per, key=lambda x: x[4])[:10]: print(f"   {L:36s} {n:3d} {rc:.2f} {pr:.2f} {fv:.2f}")
conf = collections.Counter((d["label"], p) for p, d in zip(first, R) if p != d["label"])
print("top confusions on first page (true -> predicted):"); [print(f"   {a} -> {b}: {k}") for (a, b), k in conf.most_common(12)]
