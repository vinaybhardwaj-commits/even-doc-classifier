"""Score classifier v3 on the 200-page answer key (Opus, catalogue vocabulary).
Tier 1 = printed title in catalogue -> rule; tier 2 = majority of gemini, sonnet, qwen (2 of 3), else 'review'."""
import json, csv, re, os, collections, math, sys
H = os.path.expanduser("~/mrd/dataset/gold")
L = lambda f: {json.loads(l)["id"]: json.loads(l) for l in open(f) if "error" not in l}
gold = L(f"{H}/gold2_opus.jsonl"); man = L(f"{H}/manifest.jsonl")
R = {b: L(f"{H}/v3_{b}.jsonl") for b in ("gemini", "sonnet", "qwen")}
cat = list(csv.DictReader(open(os.path.join(os.path.dirname(__file__), "..", "taxonomy", "form_catalogue.csv"))))
fam = {r["form_code"]: r["family"] for r in cat}
norm = lambda t: re.sub(r"\s+", " ", (t or "").strip()).upper()
t2f = {norm(v): r["form_code"] for r in cat for v in r["title_variants"].split(" | ") if v.strip()}
def wil(k, n, z=1.96):
    if not n: return (0, 0)
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d; return (c - h, c + h)
def line(name, pairs):
    n = len(pairs); k = sum(a == b for a, b in pairs); kf = sum(fam.get(a) == fam.get(b) for a, b in pairs); lo, hi = wil(k, n)
    print(f"  {name:34s} n={n:3d} exact {k/max(n,1):.2f} [{lo:.2f}-{hi:.2f}] family {kf/max(n,1):.2f}")
    return k, n
ids = [i for i in gold if i in man]
tier = {i: ("tier1" if t2f.get(norm(man[i]["printed_title"])) not in (None, "NOT_A_FORM_TITLE") else "tier2") for i in ids}
print("pages", len(ids), collections.Counter(tier.values()))
print("single readers vs Opus key:")
for b in R: line(b, [(R[b][i]["form_code"], gold[i]["form_code"]) for i in ids if i in R[b]])
final = {}
for i in ids:
    if tier[i] == "tier1": final[i] = t2f[norm(man[i]["printed_title"])]; continue
    votes = collections.Counter(R[b][i]["form_code"] for b in R if i in R[b])
    top, k = votes.most_common(1)[0] if votes else ("review", 0)
    final[i] = top if k >= 2 else "review"
print("v3 pipeline:")
k1, n1 = line("tier1 title rule", [(final[i], gold[i]["form_code"]) for i in ids if tier[i] == "tier1"])
auto = [i for i in ids if tier[i] == "tier2" and final[i] != "review"]
k2, n2 = line("tier2 majority (auto-filed)", [(final[i], gold[i]["form_code"]) for i in auto])
nt2 = sum(tier[i] == "tier2" for i in ids); print(f"  tier2 sent to review: {nt2 - len(auto)}/{nt2}")
line("all auto-filed pages", [(final[i], gold[i]["form_code"]) for i in ids if final[i] != "review"])
hc = [i for i in ids if gold[i]["certainty"] == "high" and final[i] != "review"]; line("auto-filed, key certainty high", [(final[i], gold[i]["form_code"]) for i in hc])
# corpus weighting: tier1 85.3% of pages; tier2 14.7% with review share from the sample
w1 = 0.853; a1 = k1 / max(n1, 1); a2 = k2 / max(n2, 1); rv = (nt2 - len(auto)) / max(nt2, 1)
print(f"corpus estimate: accuracy of auto-filed pages {(w1*a1 + (1-w1)*(1-rv)*a2)/(w1 + (1-w1)*(1-rv)):.3f}; share of all pages sent to review {(1-w1)*rv:.3f}")
err = collections.Counter((gold[i]["form_code"], final[i]) for i in ids if final[i] not in ("review", gold[i]["form_code"]))
print("errors (key <- v3):"); [print(f"   {a} <- {b} {c}") for (a, b), c in err.most_common(15)]
