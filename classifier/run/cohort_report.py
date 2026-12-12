"""Cohort keys over a whole run dir without staging any PDF (no objects needed): python -m classifier.run.cohort_report --out RUN_DIR --hospital EHRC --cohort-dir ~/rcr/cohort --to DIR
Writes DIR/cohort_index.csv and DIR/cohort_coverage.json (coverage per key over linked documents and admissions, plus a link-status split). Same code path as the `file` stage; no writes to GCS or the run dir."""
import argparse, collections, json, os
from . import file_stage as FS, cohort as CO
from .config import Ctx


def run(out, hospital, cohort_dir, to):
    ctx = Ctx(out=out, hospital=hospital); inp = FS.Inputs(ctx)
    cat = next((p.get("catalogue_version") for p in inp.pages if p.get("catalogue_version")), None)
    docs = [d for d in FS.build_docs(inp) if not all(d["cls_of"][p["id"]] == "BLANK" for p in d["pages"])]
    metas = [FS.build_meta(d, inp, ctx, cat)[0] for d in docs]
    src = CO.Sources(cohort_dir); FS.attach_cohort(metas, inp, src, ctx.uid)
    rows = [{"doc_id": m["doc_id"], "kx_uhid": m["kx_uhid"], "admission": {"encounter_id": m["admission"]["encounter_id"]}, "cohort": m["cohort"], "link_status": m["link"]["status"]} for m in metas]
    cov = CO.coverage(rows, src); cov["documents_total"] = len(rows); cov["by_link_status"] = dict(collections.Counter(r["link_status"] for r in rows))
    kx = [r for r in rows if r["cohort"] and (r["cohort"]["department"]["source"] or r["cohort"]["specialty"]["source"])]
    cov["documents_with_kx_admission"] = len(kx)
    os.makedirs(to, exist_ok=True)
    with open(os.path.join(to, "cohort_index.csv"), "wb") as f: f.write(CO.index_csv(rows))
    with open(os.path.join(to, "cohort_coverage.json"), "wb") as f: f.write(FS.jbytes(cov))
    return cov, rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--out", required=True); ap.add_argument("--hospital", required=True); ap.add_argument("--cohort-dir"); ap.add_argument("--to", required=True)
    a = ap.parse_args(); cov, _ = run(a.out, a.hospital, a.cohort_dir, a.to); print(json.dumps({k: cov[k] for k in ("documents_total", "documents", "admissions", "by_link_status", "documents_with_kx_admission")}))
