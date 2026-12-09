"""Proof-of-concept results: what TC_DOCS and OTHER really are (page 1), and whether MULTIPLE files hold several documents (all pages).
Final class per page: readers agree -> that class; disagree -> Opus referee. Nothing is written to Firestore."""
import json, os, re, collections, math
H = os.path.expanduser("~/mrd/poc")
L = lambda f: {json.loads(l)["id"]: json.loads(l) for l in open(f) if "error" not in l} if os.path.exists(f) else {}
S, G, A = L(f"{H}/p_sonnet.jsonl"), L(f"{H}/p_gemini.jsonl"), L(f"{H}/p_adj.jsonl")
samp = json.load(open(f"{H}/sample.json")); typ = {r["uid"]: r["type"] for r in samp}
def wil(k, n, z=1.96):
    if not n: return (0, 0)
    p = k/n; d = 1+z*z/n; c = (p+z*z/(2*n))/d; h = z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/d; return (c-h, c+h)
final, how = {}, collections.Counter()
for i in set(S) | set(G):
    s, g = S.get(i, {}).get("form_code"), G.get(i, {}).get("form_code")
    if s and s == g: final[i] = s; how["agree"] += 1
    elif i in A: final[i] = A[i]["form_code"]; how["opus"] += 1
    elif s or g: final[i] = s or g; how["one_reader"] += 1
print("pages classified", len(final), dict(how))
uid = lambda pid: pid.split("__p")[0]
for t in ("TC_DOCS", "OTHER"):
    ids = [i for i in final if "__p" not in i and typ.get(i) == t]; n = len(ids); c = collections.Counter(final[i] for i in ids)
    print(f"\n{t}: {n} documents (page 1)")
    for k, v in c.most_common():
        lo, hi = wil(v, n); print(f"   {k:22s} {v:5d}  {v/n:6.1%}  [{lo:.1%}-{hi:.1%}]")
docs = collections.defaultdict(list)
for i in final:
    if "__p" in i: docs[uid(i)].append((int(i.split("__p")[1]), final[i]))
multi = 0; combos = collections.Counter()
for u, pages in docs.items():
    cls = [c for _, c in sorted(pages) if c not in ("BLANK", "OTHER", "NON_MEDICAL")]
    distinct = sorted(set(cls)); combos[" + ".join(distinct) or "(blank/other only)"] += 1
    multi += len(distinct) >= 2
print(f"\nMULTIPLE: {len(docs)} documents read page by page; {multi} hold two or more document classes ({multi/max(len(docs),1):.0%})")
for k, v in combos.most_common(12): print(f"   {v:4d}  {k}")
