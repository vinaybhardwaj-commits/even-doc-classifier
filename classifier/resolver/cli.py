"""python -m classifier.resolver run --files files.jsonl --identity id.jsonl --registry reg.csv --visits visits.csv --out out.jsonl [--adjudicate]
python -m classifier.resolver run-batch --files f --identity i --registry r --visits v --out-dir d [--pages p --labels l --cap-usd 5 --offline]
python -m classifier.resolver sheet --results out.jsonl --files f --pages p --identity i --registry r --out x.xlsx
python -m classifier.resolver calibrate --results out.jsonl --labels labels.jsonl [--precision 0.995]
files.jsonl rows: {file, sha256, batch}; identity rows (identity.extract output) are joined on sha256."""
import argparse, json, sys
from ..identity import match as M
from . import config as C, ladder as L, calibrate as K
from .registry import Registry


def run(a):
    cfg = C.load(a.config)
    reg = Registry.from_files(a.registry, a.visits)
    idrows = {j["sha256"]: j for j in M._read_rows(a.identity) if "error" not in j}
    files, missing = [], 0
    for r in M._read_rows(a.files):
        row = idrows.get(r.get("sha256"))
        if row is None: row, missing = {"pages": []}, missing + 1      # unread file: stays unresolved, visible to MRD
        files.append({"file": r.get("file") or r.get("src") or r["sha256"], "batch": r.get("batch") or r.get("folder") or "", "row": row})
    adj = conf = None
    if a.adjudicate:
        from .adjudicate_bedrock import make_adjudicator
        from .crosscheck_vertex import make_confirmer
        adj, conf = make_adjudicator(profile=a.profile), make_confirmer()
    recs, card = L.Resolver(reg, cfg, adjudicate=adj, confirm=conf).resolve(files)
    with open(a.out, "w") as f:
        for r in recs: f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    with open(a.out + ".scorecard.json", "w") as f: json.dump(card, f, indent=1)
    linked = sum(r["status"] == "linked" for r in recs)
    print(f"files={len(recs)} linked={linked} unresolved={len(recs) - linked} no_identity_row={missing}")


def calibrate(a):
    recs = [json.loads(l) for l in open(a.results) if l.strip()]
    labels = K.load_labels(a.labels)
    print(json.dumps({"per_rung": K.per_rung(recs, labels), "suggested": K.suggest(recs, labels, a.precision)}, indent=1))


def sheet(a):
    from . import sheet as SH
    reg = Registry.from_files(a.registry, a.visits)
    idrows = {j["sha256"]: j for j in M._read_rows(a.identity) if "error" not in j}
    res = [json.loads(l) for l in open(a.results) if l.strip()]
    docs = [json.loads(l) for l in open(a.docs) if l.strip()] if a.docs else None
    print(json.dumps(SH.build(res, M._read_rows(a.files), M._read_rows(a.pages), idrows, reg, a.out, docs)))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.resolver")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    for k in ("files", "identity", "registry", "out"): r.add_argument("--" + k, required=True)
    r.add_argument("--visits"); r.add_argument("--config"); r.add_argument("--adjudicate", action="store_true")
    r.add_argument("--profile", default="page-classifier")
    c = sub.add_parser("calibrate"); c.add_argument("--results", required=True); c.add_argument("--labels", required=True)
    c.add_argument("--precision", type=float, default=0.995)
    b = sub.add_parser("run-batch", help="R1..R6 end to end with a USD cap; resumable (see batch.py)")
    for k in ("files", "identity", "registry", "out-dir"): b.add_argument("--" + k, required=True)
    b.add_argument("--visits"); b.add_argument("--config"); b.add_argument("--pages"); b.add_argument("--labels")
    b.add_argument("--state-dir"); b.add_argument("--cap-usd", type=float, default=5.0); b.add_argument("--offline", action="store_true")
    b.add_argument("--no-family", action="store_true"); b.add_argument("--reviewed-defaults", action="store_true", help="alias for --resolver-profile reviewed"); b.add_argument("--resolver-profile", choices=sorted(C.PROFILES), default=C.DEFAULT_PROFILE); b.add_argument("--precision", type=float, default=0.995)
    b.add_argument("--profile", default="page-classifier"); b.add_argument("--pages-dir"); b.add_argument("--objects")
    b.add_argument("--bucket"); b.add_argument("--project", default="clinical-infra"); b.add_argument("--hospital", help="only decisions made for this hospital apply"); b.add_argument("--decisions", help="review decisions: a local dir of *.jsonl or gs://bucket/review/decisions/ (human decisions beat the model)")
    s = sub.add_parser("sheet", help="patient sheet xlsx (Pages / Patients / Unlinked / Method) from a run's results")
    for k in ("results", "files", "pages", "identity", "registry", "out"): s.add_argument("--" + k, required=True)
    s.add_argument("--visits"); s.add_argument("--docs", help="doclevel results_docs.jsonl: pages take their document's link; the Method sheet reports file and document counts")
    a = ap.parse_args(argv)
    if a.cmd == "run-batch":
        from .batch import run_batch
        return run_batch(a)
    {"run": run, "calibrate": calibrate, "sheet": sheet}[a.cmd](a)
    return 0
