"""Draw the 200-page gold sample (seed 11) from the full v2 run and write single-page PDFs to ~/mrd/gold/pages.
Strata (mutually exclusive): disagree 100 | untitled+agree 60 (round-robin over model types) | titled+agree 40 (round-robin over final types)."""
import json, glob, random, os, collections
from concurrent.futures import ThreadPoolExecutor
import v2_common as c
rnd = random.Random(11); tmap = c.load_title_map()
rows = [json.loads(l) for f in sorted(glob.glob(f"{c.H}/dataset/v2_preds/task-*.jsonl")) for l in open(f)]
for r in rows: r["final_type"] = c.final_type(r["printed_title"], r["doc_type_flash"], tmap)
def spread(pool, n):
    g = collections.defaultdict(list)
    for r in pool: g[r["doc_type_flash"]].append(r)
    for v in g.values(): rnd.shuffle(v)
    keys = sorted(g); out = []; i = 0
    while len(out) < n and any(g.values()):
        k = keys[i % len(keys)]
        if g[k]: out.append(g[k].pop())
        i += 1
    return out
dis = [r for r in rows if not r["agree"]]; rnd.shuffle(dis); S = [("disagree", r) for r in dis[:100]]
used = {(r["sha256"], r["page"]) for _, r in S}
rest = [r for r in rows if r["agree"] and (r["sha256"], r["page"]) not in used]
unt = [r for r in rest if not (r["printed_title"] or "").strip()]; S += [("untitled_agree", r) for r in spread(unt, 60)]
used |= {(r["sha256"], r["page"]) for s, r in S}
tit = [r for r in rest if (r["printed_title"] or "").strip() and (r["sha256"], r["page"]) not in used]
for r in tit: r["doc_type_flash"], r["_ft"] = r["final_type"], r["doc_type_flash"]
pick = spread(tit, 40)
for r in pick: r["doc_type_flash"] = r["_ft"]
S += [("titled_agree", r) for r in pick]
obj = {r["sha256"]: r["object"] for r in c.labels()}
os.makedirs(f"{c.H}/dataset/gold/pages", exist_ok=True)
bucket, _ = c.clients()
def mk(item):
    st, r = item; pid = f"{r['sha256'][:16]}_p{r['page']}"
    fn = f"{c.H}/dataset/gold/pages/{pid}.pdf"
    if not os.path.exists(fn):
        pdf, _ = c.slice_pdf(bucket.blob(obj[r["sha256"]]).download_as_bytes(), r["page"] - 1, r["page"]); open(fn, "wb").write(pdf)
    return {"id": pid, "stratum": st, "sha256": r["sha256"], "page": r["page"], "flash": r["doc_type_flash"], "lite": r["doc_type_lite"], "agree": r["agree"],
            "printed_title": r["printed_title"], "final_gemini": r["final_type"]}
with ThreadPoolExecutor(8) as ex: man = list(ex.map(mk, S))
open(f"{c.H}/dataset/gold/manifest.jsonl", "w").write("".join(json.dumps(m) + "\n" for m in man))
print(len(man), collections.Counter(m["stratum"] for m in man), len({m["id"] for m in man}))
