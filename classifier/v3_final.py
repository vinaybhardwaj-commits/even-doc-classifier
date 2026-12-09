"""Assemble final v3 labels for every scanned page and upload to work/v3/ in the mirror bucket."""
import json, csv, os, collections
from google.cloud import storage
H = os.path.expanduser("~/mrd/dataset/v3")
MERGE = {"ADVICE_ON_DISCHARGE": "DISCHARGE_SUMMARY"}
NON = {"BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD"}
cat = {r["form_code"]: r for r in csv.DictReader(open(os.path.join(os.path.dirname(__file__), "..", "taxonomy", "form_catalogue.csv")))}
L = lambda f: {json.loads(l)["id"]: json.loads(l) for l in open(f) if "error" not in l}
S, G, A = L(f"{H}/v3_sonnet.jsonl"), L(f"{H}/v3_gemini.jsonl"), L(f"{H}/v3_adjudicated.jsonl")
n = lambda c: MERGE.get(c, c)
out = []; src = collections.Counter(); forms = collections.Counter()
for l in open(f"{H}/tier1.jsonl"):
    r = json.loads(l); out.append({**r, "form_code": n(r["form_code"]), "tier": 1, "source": "title_rule", "blank": None})
for l in open(f"{H}/tier2.jsonl"):
    r = json.loads(l); i = r["id"]; s = n(S[i]["form_code"]) if i in S else None; g = n(G[i]["form_code"]) if i in G else None
    if s and g and s == g: code, how, blank = s, "readers_agree", s in NON
    elif i in A: code, how, blank = A[i]["form_code"], "opus_adjudicator", A[i].get("blank") or A[i]["form_code"] in NON
    else: code, how, blank = (s or g), "single_reader", (s or g) in NON
    out.append({**r, "form_code": code, "tier": 2, "source": how, "blank": blank})
for o in out:
    c = cat.get(o["form_code"], {}); o["family"] = c.get("family", "UNKNOWN"); o["pulse_class"] = c.get("pulse_class", "MISC_IMAGES")
    src[o["source"]] += 1; forms[o["form_code"]] += 1
with open(f"{H}/final_labels.jsonl", "w") as f:
    for o in out: f.write(json.dumps(o) + "\n")
fam = collections.Counter(o["family"] for o in out)
summ = {"pages": len(out), "docs": len({o["sha256"] for o in out}), "by_source": dict(src), "forms_used": len(forms),
        "invalid": sum(v for k, v in forms.items() if k is None or str(k).startswith("INVALID") or k not in cat),
        "tier2_blank": sum(1 for o in out if o["tier"] == 2 and o["blank"]), "by_family": dict(fam.most_common()), "top_forms": forms.most_common(20)}
json.dump(summ, open(f"{H}/final_summary.json", "w"), indent=1)
b = storage.Client(project="clinical-infra").bucket("clinical-infra-mrd-drive-mirror")
for fn in ("final_labels.jsonl", "final_summary.json"): b.blob(f"work/v3/{fn}").upload_from_filename(f"{H}/{fn}")
print(json.dumps(summ, indent=1))
