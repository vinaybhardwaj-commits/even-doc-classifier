"""run-batch: files + identity reads (+ page labels, + truth labels) -> R1..R6 end to end, with a USD cap, resumable.

State dir (--state-dir, default <out-dir>/state): issuer.jsonl / opus.jsonl / gemini.jsonl answer caches keyed by file sha256
and cost.json. A re-run reads every answer already paid for from these (free), so a run stopped by the cap, a crash or a Ctrl-C
resumes where it was: raise --cap-usd and run the same command again. --offline never calls a model (cache misses stay
unresolved), used to replay a past run.

Outputs in --out-dir: results.jsonl, results.jsonl.scorecard.json, progress.json, [patients.xlsx if --pages], [calibration.json if --labels]."""
import json, os
from ..identity import match as M
from . import config as C, ladder as L, calibrate as K
from .meter import Meter
from .registry import Registry
from .stagecache import StageCache


def _gcs_fetch(objects_path, bucket, project):
    objs = {}
    for r in M._read_rows(objects_path): objs[r["sha256"]] = r["object"]
    box = {}
    def fetch(sha):                                   # client built on first use: a run that never needs the bucket never imports it
        if "b" not in box:
            from google.cloud import storage
            box["b"] = storage.Client(project=project).bucket(bucket)
        return box["b"].blob(objs[sha]).download_as_bytes()
    return fetch


def build_hooks(a, state, meter):
    """-> (reread, adjudicate, confirm). Offline: cache-only. Online: needs page images (--pages-dir and/or --objects + --bucket)."""
    from .issuer import make_issuer_reader
    from .adjudicate_bedrock import make_page_adjudicator
    from .crosscheck_vertex import make_page_confirmer
    ci, co, cg = (StageCache(os.path.join(state, f + ".jsonl")) for f in ("issuer", "opus", "gemini"))
    if a.offline:
        none = lambda sha, n=None: []
        return (make_issuer_reader(none, meter, ci, offline=True), make_page_adjudicator(none, meter, co, offline=True),
                make_page_confirmer(none, meter, cg, offline=True))
    from .pageimages import LocalPages
    fetch = _gcs_fetch(a.objects, a.bucket, a.project) if a.objects and a.bucket else None
    images = LocalPages(os.path.join(state, "img"), a.pages_dir, fetch)
    return (make_issuer_reader(images, meter, ci, profile=a.profile), make_page_adjudicator(images, meter, co, profile=a.profile),
            make_page_confirmer(images, meter, cg, project=a.project))


def _overrides(a):
    spec = getattr(a, "decisions", None)
    if not spec: return None
    from ..review.store import load_decisions
    from ..review.decisions import Overrides
    return Overrides(load_decisions(spec), getattr(a, "hospital", None))


def run_batch(a):
    out = a.out_dir; os.makedirs(out, exist_ok=True)
    state = a.state_dir or os.path.join(out, "state"); os.makedirs(state, exist_ok=True)
    pname = "reviewed" if a.reviewed_defaults else (getattr(a, "resolver_profile", None) or C.DEFAULT_PROFILE)
    cfg = C.load_profile(pname, a.config)
    if a.no_family: cfg["family"] = False; pname += "-nofamily"
    pinfo = C.profile_info(pname, cfg)
    reg = Registry.from_files(a.registry, a.visits)
    idrows = {j["sha256"]: j for j in M._read_rows(a.identity) if "error" not in j}
    files, missing = [], 0
    npages = {}
    for p in (M._read_rows(a.pages) if a.pages else []): npages[p["sha256"]] = max(npages.get(p["sha256"], 0), p["page"])
    for r in M._read_rows(a.files):
        row = idrows.get(r.get("sha256"))
        if row is None: row, missing = {"sha256": r.get("sha256"), "pages": []}, missing + 1
        files.append({"file": r.get("file") or r.get("src") or r["sha256"], "batch": r.get("batch") or r.get("folder") or "", "row": row, "n_pages": npages.get(r.get("sha256"))})
    meter = Meter(a.cap_usd, None if a.offline else os.path.join(state, "cost.json"))
    reread, adj, conf = build_hooks(a, state, meter)
    recs, card = L.Resolver(reg, cfg, reread=reread, adjudicate=adj, confirm=conf, overrides=_overrides(a)).resolve(files)
    rp = os.path.join(out, "results.jsonl")
    with open(rp, "w") as f:
        for r in recs: f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    with open(rp + ".scorecard.json", "w") as f: json.dump(card, f, indent=1)
    capped = any("cap_reached" in json.dumps(r.get("rung_verdicts", {})) for r in recs)
    herr = {}
    for r in recs:
        for k, v in (r.get("rung_verdicts") or {}).items():
            if str(v.get("reason", "")).startswith("hook_error"): herr[v["reason"]] = herr.get(v["reason"], 0) + 1
    linked = sum(r["status"] == "linked" for r in recs)
    prog = {"files": len(recs), "linked": linked, "unresolved": len(recs) - linked, "no_identity_row": missing, "complete": not capped and not herr, "hook_errors": herr,
            "usd": round(meter.cost["usd"], 4), "cap_usd": a.cap_usd, "offline": bool(a.offline), "profile": pinfo}
    json.dump(prog, open(os.path.join(out, "progress.json"), "w"), indent=1)
    if a.pages:
        from . import sheet as SH
        prog["sheet"] = SH.build(recs, [{**x, "file": x["file"]} for x in M._read_rows(a.files)], M._read_rows(a.pages), idrows, reg, os.path.join(out, "patients.xlsx"))
    if a.labels:
        labels = K.load_labels(a.labels)
        cal = {"per_rung": K.per_rung(recs, labels), "suggested": K.suggest(recs, labels, a.precision)}
        json.dump(cal, open(os.path.join(out, "calibration.json"), "w"), indent=1); prog["calibration"] = cal["per_rung"]
    print(json.dumps(prog))
    if capped: print("CAP REACHED: some files stopped at a model rung. Re-run the same command with a higher --cap-usd to resume (answers already paid for are cached).")
    return 0 if not capped else 3
