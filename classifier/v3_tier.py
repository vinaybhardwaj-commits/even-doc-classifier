"""Split every scanned page into tier 1 (printed title found in the EHRC form catalogue -> form decided by rule)
and tier 2 (no usable title -> three-family model vote). Reads v2 full-run outputs; writes ~/mrd/dataset/v3/tier1.jsonl, tier2.jsonl."""
import json, glob, csv, re, os, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from title_map import norm, load_title_map
H = os.path.expanduser("~/mrd")
title2form = load_title_map()
os.makedirs(f"{H}/dataset/v3", exist_ok=True)
t1 = open(f"{H}/dataset/v3/tier1.jsonl", "w"); t2 = open(f"{H}/dataset/v3/tier2.jsonl", "w"); c = collections.Counter(); f1 = collections.Counter()
for f in sorted(glob.glob(f"{H}/dataset/v2_preds/task-*.jsonl")):
    for l in open(f):
        r = json.loads(l)
        if "error" in r: continue
        pid = f"{r['sha256'][:16]}_p{r['page']}"
        form = title2form.get(norm(r.get("printed_title")))
        if form and form != "NOT_A_FORM_TITLE":
            t1.write(json.dumps({"id": pid, "sha256": r["sha256"], "page": r["page"], "form_code": form}) + "\n"); c["tier1"] += 1; f1[form] += 1
        else:
            t2.write(json.dumps({"id": pid, "sha256": r["sha256"], "page": r["page"]}) + "\n"); c["tier2"] += 1
print(dict(c), "tier1 share", round(c["tier1"] / sum(c.values()), 3)); print("top tier1 forms", f1.most_common(8))
