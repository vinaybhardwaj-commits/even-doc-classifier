"""Score the readers (Even lexicon L1) on sampled uploads against the existing Firestore document types."""
import json, csv, os, collections, math
H = os.path.expanduser("~/mrd/uploads")
L = lambda f: {json.loads(l)["id"]: json.loads(l) for l in open(f) if "error" not in l} if os.path.exists(f) else {}
S, G = L(f"{H}/u_sonnet.jsonl"), L(f"{H}/u_gemini.jsonl")
samp = {r["uid"]: r for r in json.load(open(f"{H}/sample.json"))}
l1 = list(csv.DictReader(open(os.path.join(os.path.dirname(__file__), "..", "taxonomy", "even_document_lexicon_l1.csv"))))
fold = {a: r["l1_class"] for r in l1 for a in r["absorbs_medicaldocumenttype"].split("|") if a}
def wil(k, n, z=1.96):
    if not n: return "n/a"
    p = k/n; d = 1+z*z/n; c = (p+z*z/(2*n))/d; h = z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/d; return f"{k/n:.2f} [{c-h:.2f}-{c+h:.2f}]"
ids = [i for i in samp if i in S and i in G]
print("scored", len(ids), "of", len(samp))
lab = {i: fold.get(samp[i]["type"], samp[i]["type"]) for i in ids}
notc = [i for i in ids if samp[i]["type"] != "TC_DOCS"]
for b, R in (("sonnet", S), ("gemini", G)):
    print(f"{b} vs Firestore label (L1):", wil(sum(R[i]["form_code"] == lab[i] for i in notc), len(notc)))
agree = [i for i in notc if S[i]["form_code"] == G[i]["form_code"]]
print("readers agree:", len(agree), "/", len(notc), "| agreed reading = Firestore label:", wil(sum(S[i]["form_code"] == lab[i] for i in agree), len(agree)))
per = collections.defaultdict(lambda: [0, 0])
for i in agree:
    per[samp[i]["type"]][0] += S[i]["form_code"] == lab[i]; per[samp[i]["type"]][1] += 1
print("per Firestore type (agreed readings matching label / agreed):")
for t, (k, n) in sorted(per.items(), key=lambda x: x[1][0] / max(x[1][1], 1)): print(f"   {t:40s} {k}/{n}")
conf = collections.Counter((lab[i], S[i]["form_code"]) for i in agree if S[i]["form_code"] != lab[i])
print("label -> agreed reading:"); [print(f"   {a} -> {b} {c}") for (a, b), c in conf.most_common(15)]
tc = [i for i in ids if samp[i]["type"] == "TC_DOCS"]
print("TC_DOCS read as (agreed only):", collections.Counter(S[i]["form_code"] for i in tc if S[i]["form_code"] == G[i]["form_code"]).most_common(), "| agreed", sum(S[i]["form_code"] == G[i]["form_code"] for i in tc), "/", len(tc))
