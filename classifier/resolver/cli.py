"""python -m classifier.resolver run --files files.jsonl --identity id.jsonl --registry reg.csv --visits visits.csv --out out.jsonl [--adjudicate]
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


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.resolver")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    for k in ("files", "identity", "registry", "out"): r.add_argument("--" + k, required=True)
    r.add_argument("--visits"); r.add_argument("--config"); r.add_argument("--adjudicate", action="store_true")
    r.add_argument("--profile", default="page-classifier")
    c = sub.add_parser("calibrate"); c.add_argument("--results", required=True); c.add_argument("--labels", required=True)
    c.add_argument("--precision", type=float, default=0.995)
    a = ap.parse_args(argv)
    {"run": run, "calibrate": calibrate}[a.cmd](a)
    return 0
