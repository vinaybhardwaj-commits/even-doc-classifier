"""python -m classifier.review build   --resolve-dir D --files f.jsonl --identity i.jsonl --registry r.csv --visits v.csv --hospital EHRC --batch-id B
                                      --sink gs://clinical-infra-mrd-drive-mirror | <dir> [--uid-map m.csv --dobmob d.csv --decisions gs://.../review/decisions/ --render --limit N --only sha,...]
python -m classifier.review export-training --decisions DIR_OR_GS --records DIR_OR_GS_PREFIX --out examples.jsonl"""
import argparse, json, os
from ..identity import match as M
from ..resolver.registry import Registry
from ..resolver import config as C


def _sink(spec):
    from .store import LocalSink, GcsSink
    return GcsSink(spec[5:].split("/")[0]) if spec.startswith("gs://") else LocalSink(spec)


def build(a):
    from . import records as R
    from .decisions import Overrides
    from .store import load_decisions
    d = a.resolve_dir
    res_path = a.results or os.path.join(d, "pathB", "results_ab.jsonl")
    if not os.path.exists(res_path): res_path = os.path.join(d, "results.jsonl")
    results = [json.loads(l) for l in open(res_path) if l.strip()]
    if a.doc_results: results = R.results_from_docs([json.loads(l) for l in open(a.doc_results) if l.strip()], [json.loads(l) for l in open(a.blank_forms) if l.strip()] if a.blank_forms else None)      # the resolver's own per-document reason codes
    reg = Registry.from_files(a.registry, a.visits)
    idrows = {j["sha256"]: j for j in M._read_rows(a.identity) if "error" not in j}
    files = M._read_rows(a.files)
    pages = M._read_rows(a.pages or os.path.join(d, "pages.jsonl"))
    ov = Overrides(load_decisions(a.decisions), a.hospital) if a.decisions else None
    uid, dm = R.load_maps(a.uid_map, a.dobmob)
    only = set(a.only.split(",")) if a.only else None
    cfg = C.load_profile(a.resolver_profile)
    recs = R.build_records(results, files, pages, idrows, reg, a.hospital, a.batch_id, cfg, uid, dm, ov, only=only)
    if getattr(a, "post_records", None): recs = a.post_records(recs)      # batch runner: add / amend records (pipeline_error) before they are written
    if a.limit: recs = recs[: a.limit]
    sink = _sink(a.sink)
    n = R.write_all(sink, recs, a.hospital, a.batch_id)
    if getattr(a, "records_out", None) is not None: a.records_out.extend(recs)
    rendered = 0
    if a.render:
        from google.cloud import storage
        b = storage.Client(project="clinical-infra").bucket(a.objects_bucket)
        objs = {r["sha256"]: r["object"] for r in M._read_rows(a.objects)} if a.objects else {}
        for sha in sorted({r["sha256"] for r in recs}):
            data = b.blob(objs.get(sha) or f"objects/{sha}.pdf").download_as_bytes()
            rendered += R.render_pages(sink, sha, data)
    from collections import Counter
    print(json.dumps({"records": n, "by_primary_reason": Counter(r["primary_reason"] for r in recs).most_common(), "pages_rendered": rendered}))
    return 0


def export_training(a):
    from .store import load_decisions
    from .decisions import training_examples
    recs = {}
    for p in _walk(a.records):
        j = json.loads(open(p).read()); recs[j["sha256"]] = j
    ex = training_examples(load_decisions(a.decisions), recs)
    with open(a.out, "w") as f:
        for e in ex: f.write(json.dumps(e, ensure_ascii=False) + "\n")
    print(json.dumps({"examples": len(ex)}))
    return 0


def _walk(root):
    for dp, _, fs in os.walk(root):
        for f in fs:
            if f.endswith(".json"): yield os.path.join(dp, f)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.review")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    for k in ("resolve-dir", "files", "identity", "registry", "hospital", "batch-id", "sink"): b.add_argument("--" + k, required=True)
    for k in ("visits", "results", "doc-results", "blank-forms", "pages", "uid-map", "dobmob", "decisions", "only", "objects"): b.add_argument("--" + k)
    b.add_argument("--resolver-profile", default=C.DEFAULT_PROFILE); b.add_argument("--limit", type=int)
    b.add_argument("--render", action="store_true"); b.add_argument("--objects-bucket", default="clinical-infra-mrd-drive-mirror")
    e = sub.add_parser("export-training")
    for k in ("decisions", "records", "out"): e.add_argument("--" + k, required=True)
    a = ap.parse_args(argv)
    return {"build": build, "export-training": export_training}[a.cmd](a)
