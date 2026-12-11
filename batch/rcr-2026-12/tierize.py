import json, os, sys, collections
sys.path.insert(0, os.path.expanduser("~/repos/even-doc-classifier/classifier"))
from title_map import norm, load_title_map
H = os.path.expanduser("~/rcr"); tm = load_title_map(); c = collections.Counter()
t1 = open(f"{H}/tier1.jsonl", "w"); t2 = open(f"{H}/tier2_ids.txt", "w")
import itertools
for l in itertools.chain(open(f"{H}/gemini_titles.jsonl"), open(f"{H}/gemini_titles_B.jsonl") if os.path.exists(f"{H}/gemini_titles_B.jsonl") else []):
    r = json.loads(l)
    if "error" in r: c["error"] += 1; continue
    f = tm.get(norm(r.get("printed_title")))
    if f and f != "NOT_A_FORM_TITLE":
        t1.write(json.dumps({"id": r["id"], "form_code": f, "printed_title": r.get("printed_title")}) + "\n"); c["tier1"] += 1
    else:
        t2.write(r["id"] + "\n"); c["tier2"] += 1
print(dict(c), "tier1 share", round(c["tier1"] / max(1, c["tier1"] + c["tier2"]), 3))
