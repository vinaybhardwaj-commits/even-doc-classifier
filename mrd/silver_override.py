"""Recompute silver numbers with the title override, from existing full-run outputs (no re-run).
final_type = unambiguous title_map entry (plus title_manual.csv) if the page's printed title matches, else the model type."""
import json, glob, csv, collections, os, re
import v2_common as c
P = f"{c.H}/dataset/v2_preds"
rows = [json.loads(l) for f in sorted(glob.glob(P + "/task-*.jsonl")) for l in open(f)]
tmap = c.load_title_map(); src = {r["normalised_title"]: r.get("source", "") for r in csv.DictReader(open(os.path.expanduser("~/code/even-mrd/taxonomy/title_map.csv")))}
for r in rows:
    r["model_type"] = r["doc_type_flash"]; r["final_type"] = c.final_type(r["printed_title"], r["doc_type_flash"], tmap)
ch = [r for r in rows if r["final_type"] != r["model_type"]]
print(f"pages {len(rows)}; titled pages matching an override entry {sum(c.norm_title(r['printed_title']) in tmap for r in rows)}; pages whose type CHANGED {len(ch)} ({len(ch)/len(rows):.4f})")
print("changes (model_type -> final_type):"); [print(f"   {a} -> {b}: {k}") for (a, b), k in collections.Counter((r['model_type'], r['final_type']) for r in ch).most_common(12)]
lex = [r for r in rows if src.get(c.norm_title(r["printed_title"])) == "lexical" and c.norm_title(r["printed_title"]) in tmap]
lexmap = {t: tmap[t] for t in tmap if src.get(t) == "lexical"}
def agree(key): return sum(r[key] == lexmap[c.norm_title(r["printed_title"])] for r in lex) / len(lex)
print(f"SILVER lexical titles ({len(lex)} pages): model_type agrees {agree('model_type'):.3f} -> final_type {agree('final_type'):.3f} (final is ~tautological: the override IS the title map)")
# honest residual: pages with a title NOT covered by the map, and untitled pages, are unchanged
unc = [r for r in rows if c.norm_title(r["printed_title"]) not in tmap]
print(f"pages not covered by any override entry: {len(unc)} ({len(unc)/len(rows):.3f}); of which agree=true {sum(r['agree'] for r in unc)/len(unc):.3f}")
# test-set effect on vendor labels
lab = {r["sha256"]: r["label"] for r in c.labels()}; ts = {t["sha256"] for t in c.test_rows()}
by = collections.defaultdict(list)
for r in rows:
    if r["sha256"] in ts: by[r["sha256"]].append(r)
for key in ("model_type", "final_type"):
    n = len(by); f1 = sum(sorted(v, key=lambda r: r["page"])[0][key] == lab[s] for s, v in by.items()); ct = sum(any(r[key] == lab[s] for r in v) for s, v in by.items())
    print(f"test set ({n} docs) {key}: first-page top1 {f1/n:.3f}, label among page types {ct/n:.3f}")
