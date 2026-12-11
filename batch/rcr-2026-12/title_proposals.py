"""For every printed title the catalogue does not know, ask Opus (Bedrock, session form-novelty) whether it is an
existing catalogue form under another title, or a new form. Writes ~/rcr/title_proposals.jsonl (no page content)."""
import json, os, sys, collections, io
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.expanduser("~/repos/even-doc-classifier"))
sys.path.insert(0, os.path.expanduser("~/repos/even-doc-classifier/classifier"))
from title_map import norm, load_title_map
from classifier.novelty import propose as P
import fitz
H = os.path.expanduser("~/rcr"); tm = load_title_map()
groups = collections.defaultdict(list); codes = collections.defaultdict(collections.Counter)
for l in open(f"{H}/gemini_titles.jsonl"):
    r = json.loads(l)
    if "error" in r: continue
    t = norm(r.get("printed_title"))
    if not t or (tm.get(t) and tm[t] != "NOT_A_FORM_TITLE"): continue
    groups[t].append(r["id"]); codes[t][r.get("form_code", "")] += 1
done = set()
out = f"{H}/title_proposals.jsonl"
if os.path.exists(out): done = {json.loads(l).get("raw_title") for l in open(out)}
def small(i):
    pm = fitz.Pixmap(os.path.join(H, "routed", "pages", i + ".png"))
    if max(pm.width, pm.height) > 1400:
        f = 1400 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * f), int(pm.height * f), None)
    return (pm.tobytes("jpeg", jpg_quality=80), "jpeg")
client = P.make_client(); rows = P.load_rows(); usage = []
def one(t):
    ids = groups[t]
    try:
        p, u = P.propose(client, [small(i) for i in ids[:4]], dict(codes[t]), rows)
        usage.append(u)
        return {**{k: v for k, v in P.proposal_row(t, len(ids), p).items() if k != "cluster"}, "raw_title": t, "n_pages": len(ids)}
    except Exception as e:
        return {"title": t, "n_pages": len(ids), "error": repr(e)[:200]}
todo = [t for t in sorted(groups, key=lambda t: -len(groups[t])) if t not in done]
with open(out, "a") as f, ThreadPoolExecutor(8) as ex:
    for r in ex.map(one, todo): f.write(json.dumps(r, ensure_ascii=False) + "\n"); f.flush()
print("titles", len(groups), "done now", len(todo), "cost", P.cost([u for u in usage if u]) if usage else 0)
