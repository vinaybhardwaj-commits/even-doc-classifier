"""Stage A: cheap-tier decision -> escalate ids. Stage B (after sonnet/opus): final untitled labels."""
import json, glob, collections, sys, os
os.chdir(os.path.expanduser("~/mrd/v4"))
CHEAP = ["gflash","glite","kimi","qwen3vl","gemma3","mistral3","novapro"]
L = lambda m: {json.loads(l)["id"]: json.loads(l).get("form_code") for l in open(f"cls_{m}.jsonl") if '"error"' not in l} if os.path.exists(f"cls_{m}.jsonl") else {}
V = {m: L(m) for m in CHEAP + ["sonnet", "opus"]}
ids = sorted(set().union(*[set(V[m]) for m in CHEAP]))
def top(models, i):
    c = collections.Counter(V[m].get(i) for m in models if V[m].get(i) and not V[m][i].startswith("INVALID"))
    if not c: return None, 0
    t, k = c.most_common(1)[0]; return t, k / len(models)
stage = sys.argv[1]
if stage == "A":
    esc = [i for i in ids if top(CHEAP, i)[1] < 0.8]
    open("escalate_ids.txt", "w").write("\n".join(esc)); print("pages", len(ids), "cheap-decided", len(ids) - len(esc), "escalate", len(esc))
else:
    out = open("final_untitled.jsonl", "w"); how = collections.Counter()
    for i in ids:
        t, s = top(CHEAP, i)
        if s >= 0.8: d = "panel_cheap"
        else:
            t, s = top(CHEAP + ["sonnet", "opus"], i)
            if s >= 0.6: d = "panel_full"
            else: t, d = (V["opus"].get(i) or t), "opus_vote"
        how[d] += 1; out.write(json.dumps({"id": i, "form_code": t, "decided_by": d, "agreement": round(s, 3)}) + "\n")
    print("pages", len(ids), dict(how))
