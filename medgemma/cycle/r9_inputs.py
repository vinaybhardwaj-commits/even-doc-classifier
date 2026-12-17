"""Round-9 label inputs (no patient text): normalised pipeline pages, document segments, Opus agreement counts.
  python -m cycle.r9_inputs --out ~/rcr/medgemma/r9 --ehrc-manifest m.jsonl --ehbr-manifest m.jsonl
Ids are sha256_<page 0-based, 4 digits>. Pipeline = run-ehrc-v6 classify + run-ehbr/*/classify (decided_by kept; v6 'label' rows take decided_by from final_labels.jsonl).
Segments come from the filing manifests (doc_id 'sha:first-last', 1-based pages) -> rows {id, doc_id}.
Two-teacher check: an Opus page read carries form_code, but the Opus read prompt is given the pipeline form_code as shard metadata (teach/PROMPT.md, build_max.py), so Opus==pipeline is an echo, not an independent label.
This module counts the agreement and reports it as 'circular'; it does not write those rows as verified."""
import argparse, collections, glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
TITLE = lambda d: str(d or "").startswith("title_rule")
def pid(sha, page): return f"{sha}_{int(page):04d}"
def pipeline(rcr=C.RCR):
    fl = {r["id"]: r for r in C.J(f"{rcr}/final_labels.jsonl")}; out = {}
    files = [(f"{rcr}/run-ehrc-v6/classify/pages.jsonl", "EHRC")] + [(p, "EHBR") for p in sorted(glob.glob(f"{rcr}/run-ehbr/*/classify/pages.jsonl"))]
    for f, hosp in files:
        for r in C.J(f):
            if not r.get("sha256") or r.get("page") is None or not r.get("form_code"): continue
            i = pid(r["sha256"], r["page"]); d = r.get("decided_by")
            if d == "label" and i in fl: d = fl[i].get("decided_by")
            out[i] = dict(id=i, form_code=r["form_code"], decided_by=d, blank=r.get("blank"), hospital=hosp)
    return out
def segments(manifests):
    docs = {}
    for f in manifests:
        for r in C.J(f):
            d, a, b, s = r.get("doc_id"), r.get("first_page"), r.get("last_page"), r.get("sha256")
            if d and s and a and b and d not in docs: docs[d] = (s, int(a), int(b), r.get("hospital"))
    return [dict(id=pid(s, p - 1), doc_id=d, hospital=h) for d, (s, a, b, h) in docs.items() for p in range(a, b + 1)]
def opus_reads(rcr=C.RCR):
    o = {}
    for f in sorted(glob.glob(f"{rcr}/teach/out_bedrock_opus_*.jsonl")):
        for r in C.J(f):
            if r.get("page_id") and r.get("form_code"): o[r["page_id"]] = r["form_code"]
    return o
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", required=True); ap.add_argument("--ehrc-manifest", nargs="+", required=True); ap.add_argument("--ehbr-manifest", nargs="+", required=True); a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True); P = pipeline(); seg = segments(a.ehrc_manifest + a.ehbr_manifest); O = opus_reads()
    with open(a.out + "/pipeline.jsonl", "w") as f:
        for r in P.values(): f.write(json.dumps(r) + "\n")
    with open(a.out + "/segments.jsonl", "w") as f:
        for r in seg: f.write(json.dumps(r) + "\n")
    ag = collections.Counter()
    for i, c in O.items():
        p = P.get(i)
        if not p: ag["opus_page_not_in_pipeline"] += 1; continue
        ag[("titled" if TITLE(p["decided_by"]) else "untitled") + (":equal" if p["form_code"] == c else ":differ")] += 1
    S = dict(pipeline_pages=len(P), untitled_pages=sum(not TITLE(r["decided_by"]) for r in P.values()), segment_pages=len(seg), segment_docs=len({r["doc_id"] for r in seg}), opus_reads=len(O), opus_vs_pipeline=dict(ag),
             note="Opus form_code echoes the pipeline form_code given as shard metadata: agreement is circular, not a verified label")
    json.dump(S, open(a.out + "/inputs.summary.json", "w"), indent=1); print(json.dumps(S, indent=1))
if __name__ == "__main__": main()
