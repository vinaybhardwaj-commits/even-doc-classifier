import json, glob, csv, collections, itertools
gold = {json.loads(l)["id"]: json.loads(l)["form_code"] for l in open("../data/gold2_opus.jsonl")}
L1 = {r["form_code"]: r["l1_class"] for r in csv.DictReader(open("../taxonomy/even_document_lexicon_l2_ehrc_paper.csv"))}
l1 = lambda c: L1.get(c, c)
P = {}
for f in sorted(glob.glob("cls_*.jsonl")):
    n = f[4:-6]; P[n] = {}
    for l in open(f):
        r = json.loads(l)
        if "error" not in r: P[n][r["id"]] = r["form_code"]
print("model      n   form-exact  L1-class   invalid")
for n, p in P.items():
    ids = [i for i in gold if i in p]
    ex = sum(p[i] == gold[i] for i in ids); c1 = sum(l1(p[i]) == l1(gold[i]) for i in ids); inv = sum(p[i].startswith("INVALID") for i in ids)
    print(f"{n:9s} {len(ids):4d}  {ex/len(ids):.1%}       {c1/len(ids):.1%}     {inv}")
names = [n for n in P if len(P[n]) >= 190]
def vote(combo, i, f=lambda c: c):
    c = collections.Counter(f(P[m][i]) for m in combo if i in P[m]); return c.most_common(1)[0] if c else (None, 0)
res = []
for k in (3, 5, 7, len(names)):
    for combo in itertools.combinations(names, k):
        ex = sum(vote(combo, i)[0] == gold[i] for i in gold); res.append((ex, k, combo))
res.sort(reverse=True)
print("\nplurality vote, form-exact (top 5):")
for ex, k, c in res[:5]: print(f"{ex/len(gold):.1%} k={k} {'+'.join(c)}")
allv = res[[r[2] for r in res].index(tuple(names))]
print(f"all {len(names)}: {allv[0]/len(gold):.1%}")
# agreement-based confidence: when top-vote share >= t, accuracy and coverage
for t in (1.0, 0.8, 0.6):
    cov = acc = 0
    for i in gold:
        c, n = vote(names, i); share = n / len([m for m in names if i in P[m]])
        if share >= t: cov += 1; acc += c == gold[i]
    print(f"all {len(names)} models agree >= {t:.0%}: covers {cov/len(gold):.0%} of pages, {acc/max(cov,1):.1%} correct")
