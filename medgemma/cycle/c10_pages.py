"""C10 step 1a: the untitled pipeline pages to label blind. Untitled = decided_by not title_rule*. Every answer-key page and every FILE holding one is excluded (required exclusion guard; fails closed).
  python -m cycle.c10_pages --pipeline ~/rcr/medgemma/r9/pipeline.jsonl --out ~/rcr/medgemma/c10
Writes pages.txt (ids only, no labels) and pages.summary.json. The pipeline label stays in pipeline.jsonl and is read only by the comparison step, never by the labeller."""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C, exclusion as X
TITLE = lambda d: str(d or "").startswith("title_rule")
def untitled_ids(pipeline_path, ex):
    ids = [r["id"] for r in C.J(pipeline_path) if not TITLE(r.get("decided_by"))]
    if not ex.pages: raise X.LeakError("exclusion list is empty")
    bad = set(ex.hits(ids)); keep = [i for i in ids if i not in bad]
    X.assert_clean(keep, ex, "C10 blind page list")
    return keep, len(ids), len(bad)
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--pipeline", required=True); ap.add_argument("--out", required=True); a = ap.parse_args()
    ex = X.load(); keep, n, nb = untitled_ids(a.pipeline, ex); os.makedirs(a.out, exist_ok=True)
    open(a.out + "/pages.txt", "w").write("\n".join(keep) + "\n")
    S = dict(untitled=n, excluded_key_pages_or_files=nb, pages=len(keep), exclusion_sha=ex.meta.get("sha256"), by_source=ex.meta.get("by_source"))
    json.dump(S, open(a.out + "/pages.summary.json", "w"), indent=1); print(json.dumps(S, indent=1)[:900])
if __name__ == "__main__": main()
