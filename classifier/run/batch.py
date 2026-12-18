"""One upload batch, end to end:  python -m classifier.run.batch --batch <batch_id>

fetch (inbox manifest + objects + reference data) -> ingest -> route -> classify -> read -> identity -> resolve -> doclevel -> report -> file -> review -> summary.
Stages are the existing classifier.run stages (no logic changed here). This module only adds: the batch -> manifest adapter, GCS stage markers + work-dir sync (idempotent,
resumable in a fresh container), stage retries with backoff, `pipeline_error` review records for pages that still failed, the filing upload and the run summary.

Layout (bucket = mirror bucket, default clinical-infra-mrd-drive-mirror):
  filing-staging/<hosp>/batch-<id>/            the filing package (same layout as run-20261212b) + run_summary.json
  review/<HOSP>/<key>.json, review/<HOSP>/index/batch-<id>.csv, review/pages/<sha>/<n>.jpg
  pipeline/markers/<id>/<stage>.json           stage markers (written after the stage's files are synced)
  pipeline/work/<id>/...                       work dir snapshot (everything except fetched source objects)
  pipeline/locks/<id>.json                     one runner per batch
Reference data (never Metabase): <mirror>/<ref prefix>/ = registry.csv visits.csv uid_map.csv [nomember_map.csv no_even_record.txt dobmob.csv cohort/*.csv MANIFEST.json]; ref/LATEST names the prefix."""
import argparse, hashlib, json, os, re, sys, time, traceback, uuid
from argparse import Namespace
from .batch_store import LocalStore, GcsStore, StageMarkers, sync_up, sync_down
from .config import HOSPITALS, read_jsonl, STAGES
from . import orchestrator, ledger as LG, routing as RT

PIPELINE_STAGES = ["ingest", "route", "classify", "read", "identity", "resolve", "doclevel", "report", "file", "review"]
MODEL_STAGES = {"classify", "read", "identity", "resolve"}      # stages that call models: retried with backoff (resumable per page: finished pages are kept)
PROCESSABLE = ("received", "queued", "processed", "needs_attention", "failed")      # same set intake processes; duplicates / unfinished uploads are not
EXT_KIND = {"pdf": "pdf", "png": "image", "jpg": "image", "jpeg": "image", "tif": "image", "tiff": "image"}
LOCK_TTL_S = 6 * 3600
REQUIRED_REF = ("registry.csv", "visits.csv", "uid_map.csv")
now_s = lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class BatchError(Exception): pass


def jdump(o): return json.dumps(o, ensure_ascii=False, sort_keys=True, indent=1)


# --------------------------------------------------------------------------------------------- inputs
def load_manifest(inbox, batch_id):
    raw = inbox.get(f"inbox/batches/{batch_id}/manifest.json")
    if not raw: raise BatchError(f"batch {batch_id}: no manifest in the inbox bucket")
    return json.loads(raw)


def safe_name(n):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename((n or "").replace("\\", "/"))).strip("._")[:80] or "file"


def object_rel(m, f):
    """Unique, stable per-object key: <hospital name>/<batch>/<sha256[:12]>_<safe upload name>. Two different files that share an upload name never collapse into one resolver file, and the
    upload name / folder is never evidence (the operator only defines a batch). The folder is the batch folder, so folder-family stays off. An upload manifest's own `rel` is ignored (tests may opt in)."""
    return f"{HOSPITALS[m['_hospital']]['name']}/{m['batch_id']}/{f['sha256'][:12]}_{safe_name(f.get('original_name') or f['sha256'])}"


def fileset_digest(m):
    return hashlib.sha256("\n".join(sorted(f["sha256"] for f in m.get("files", []) if f.get("status") in PROCESSABLE and f.get("sha256"))).encode()).hexdigest()[:16]


def _download(store, key, dest, sleep, tries=3, backoff=2.0):
    """-> True (downloaded) / False (not in this store). A missing object is final; any other error (transient GCS) is retried with back-off, then raised."""
    for k in range(tries):
        try: store.download(key, dest); return True
        except FileNotFoundError: return False
        except Exception as e:
            if os.path.isfile(dest + ".part"): os.remove(dest + ".part")
            if type(e).__name__ == "NotFound": return False
            if k + 1 == tries: raise
            sleep(backoff * (3 ** k))


def fetch_objects(inbox, mirror, m, objects_dir, log=print, sleep=time.sleep, trust_rel=False):
    """-> (rows for the ingest manifest, problems). Source objects: inbox/objects/<sha>.<ext>, else the mirror's objects/<sha>.<ext>. Idempotent (existing local files are kept)."""
    os.makedirs(objects_dir, exist_ok=True)
    rows, problems, seen = [], [], set()
    for f in m.get("files", []):
        sha, ext = f.get("sha256"), (f.get("ext") or "pdf").lower()
        if f.get("status") not in PROCESSABLE or sha in seen: continue
        seen.add(sha)
        if ext not in EXT_KIND: problems.append({"sha256": sha, "stage": "fetch", "error": "unsupported_kind"}); continue
        dest = os.path.join(objects_dir, f"{sha}.{ext}")
        if not os.path.isfile(dest):
            try: got = any(_download(st, key, dest, sleep) for st, key in ((inbox, f"inbox/objects/{sha}.{ext}"), (mirror, f"objects/{sha}.{ext}")))
            except Exception as e: got = False; log(f"fetch {sha[:12]}: {type(e).__name__} after retries")
            if not got: problems.append({"sha256": sha, "stage": "fetch", "error": "object_missing"}); continue
        rows.append({"rel": (f.get("rel") if trust_rel and f.get("rel") else object_rel(m, f)), "size": os.path.getsize(dest), "kind": EXT_KIND[ext], "sha256": sha, "object": os.path.abspath(dest), "status": "uploaded"})
    return rows, problems


def fetch_reference(mirror, ref_prefix, ref_dir, log=print):
    if ref_prefix is None:
        raw = mirror.get("ref/LATEST")
        if not raw: raise BatchError("no reference data: ref/LATEST is missing in the mirror bucket (see docs/PIPELINE-PROD.md, 'Refreshing reference data')")
        ref_prefix = raw.decode().strip()
    ref_prefix = ref_prefix.strip("/") + "/"
    n = sync_down(mirror, ref_prefix, ref_dir)
    missing = [r for r in REQUIRED_REF if not os.path.isfile(os.path.join(ref_dir, r))]
    if missing: raise BatchError(f"reference data {ref_prefix} lacks {missing}")
    log(f"reference data {ref_prefix}: {n} files")
    return ref_prefix


def acquire_lock(store, batch_id, holder, ttl=LOCK_TTL_S, now=time.time):
    key = f"pipeline/locks/{batch_id}.json"
    body = json.dumps({"holder": holder, "at": now()})
    if store.put_if_absent(key, body): return True
    try: cur = json.loads(store.get(key) or b"{}")
    except ValueError: cur = {}
    if cur.get("holder") == holder or now() - float(cur.get("at") or 0) > ttl:      # same Cloud Run execution (a task retry) or a dead holder
        store.put(key, body, "application/json"); return True
    return False


def release_lock(store, batch_id, holder):
    key = f"pipeline/locks/{batch_id}.json"
    try: cur = json.loads(store.get(key) or b"{}")
    except ValueError: cur = {}
    if cur.get("holder") == holder: store.delete(key)


# --------------------------------------------------------------------------------------------- ctx
def build_ctx(a, out, hosp, source, objects_dir, ref_dir, filing_dir, prefix, max_usd, log):
    """Ctx from the same parser as `python -m classifier.run` so every field is set the way the CLI sets it."""
    from . import cli
    r = lambda n: os.path.join(ref_dir, n)
    opt = lambda n: r(n) if os.path.isfile(r(n)) else None
    argv = ["--source", source, "--hospital", hosp, "--out", out, "--objects-dir", objects_dir, "--max-usd", str(max_usd), "--registry", r("registry.csv"), "--visits", r("visits.csv"),
            "--filing-dir", filing_dir, "--filing-prefix", prefix, "--filing-uid-map", r("uid_map.csv"), "--filing-target", "even-prod", "--resolver-online"]
    if max_usd > 0: argv += ["--readers", "bedrock"]
    if os.path.isdir(r("cohort")): argv += ["--cohort-dir", r("cohort")]
    if opt("nomember_map.csv"): argv += ["--filing-nomember-map", opt("nomember_map.csv")]
    if opt("no_even_record.txt"): argv += ["--filing-no-even-record", opt("no_even_record.txt")]
    if a.decisions is None: argv += ["--no-decisions"]
    else: argv += ["--decisions", a.decisions]
    for flag, v in (("--seed-dir", a.seed_dir), ("--identity-cache", a.identity_cache), ("--max-lanes-glob", a.max_lanes_glob)):
        if v: argv += [flag, v]
    if a.max_lanes_glob and "--readers" not in argv: argv += ["--readers", "max-lanes"]
    ctx = cli.build_ctx(cli.build_parser().parse_args(argv))
    ctx.log = log
    if a.max_lanes_glob and "max-lanes" not in ctx.readers: ctx.readers = ["max-lanes"] + ctx.readers
    return ctx


# --------------------------------------------------------------------------------------------- stages that are not in the orchestrator
def doclevel_stage(ctx):
    """Document-level linking (classifier.resolver.doclevel): the `file` stage reads resolve/results_docs.jsonl. Offline: model answers only from the resolve stage's cache."""
    import subprocess
    from .identity_stage import resolver_env
    rd = ctx.resolve_dir; env, cwd = resolver_env(ctx); A = os.path.abspath
    out = os.path.join(rd, "doclevel")
    cmd = [sys.executable, "-m", "classifier.resolver.doclevel", "--files", A(ctx.files_jsonl), "--identity", A(ctx.identity_jsonl), "--registry", A(os.path.join(rd, "registry.csv")),
           "--pages", A(ctx.pages_jsonl), "--profile", ctx.resolver_profile, "--hospital", ctx.hospital, "--out-dir", A(out)]
    if os.path.isfile(os.path.join(rd, "visits.csv")): cmd += ["--visits", A(os.path.join(rd, "visits.csv"))]
    if os.path.isdir(os.path.join(rd, "state")): cmd += ["--state-dir", A(os.path.join(rd, "state"))]
    with open(ctx.p("resolve", "doclevel.log"), "a") as lg:
        lg.write("$ " + " ".join(cmd) + "\n"); lg.flush()
        cp = subprocess.run(cmd, env=env, cwd=cwd, stdout=lg, stderr=subprocess.STDOUT)
    src = os.path.join(out, "results_docs.jsonl")
    if cp.returncode != 0 or not os.path.exists(src): raise RuntimeError(f"doclevel failed (rc={cp.returncode}); see {ctx.p('resolve', 'doclevel.log')}")
    os.replace(src, os.path.join(rd, "results_docs.jsonl"))
    try: info = json.load(open(os.path.join(out, "summary.json")))
    except (OSError, ValueError): info = {}
    return {k: info.get(k) for k in ("files", "documents", "documents_linked", "files_partially_linked")}


def page_errors(ctx):
    """{sha256: {"stages": set, "pages": set(1-based)}}: pages the models still could not do after every retry (classify unresolved / read gave up / no identity)."""
    out = {}
    def add(sha, stage, page=None):
        e = out.setdefault(sha, {"stages": set(), "pages": set()}); e["stages"].add(stage)
        if page is not None: e["pages"].add(int(page))
    pages = read_jsonl(ctx.pages_jsonl); by_id = {p["id"]: p for p in pages}
    for p in pages:
        if p.get("decided_by") in ("unresolved", "pending_model") and not p.get("blank") and ctx.max_usd > 0: add(p["sha256"], "classify", p["page"] + 1)
    for r in read_jsonl(ctx.read_pending):
        if r.get("reason") == "bedrock_incomplete" and r["id"] in by_id: add(by_id[r["id"]]["sha256"], "read", by_id[r["id"]]["page"] + 1)
    for r in read_jsonl(ctx.identity_jsonl):
        if r.get("error") and r.get("sha256"): add(r["sha256"], "identity")
    return out


def make_post_records(errs, ctx, batch_id, files, extra=()):
    """review.cli.build hook: amend the record of a file that had page errors (reason pipeline_error leads), add one for files with no record at all (and for fetch problems)."""
    import datetime as dt
    from ..review import records as R
    rel = {f["sha256"]: (f.get("rel") or f["file"]) for f in files}
    def post(recs):
        have = {}
        for r in recs: have.setdefault(r["sha256"], []).append(r)
        for sha, e in sorted(errs.items()):
            tag = ["pipeline_error:" + s for s in sorted(e["stages"])]
            for r in have.get(sha, []):
                r["reasons"] = ["pipeline_error"] + tag + [x for x in r["reasons"] if x != "pipeline_error"]; r["primary_reason"] = "pipeline_error"
            if sha not in have: recs.append(_error_record(ctx, batch_id, sha, rel.get(sha, sha), ["pipeline_error"] + tag, sorted(e["pages"])))
        for x in extra:
            if x["sha256"] not in have and x["sha256"] not in errs: recs.append(_error_record(ctx, batch_id, x["sha256"], x.get("rel") or x["sha256"], ["pipeline_error", f"pipeline_error:{x['stage']}:{x['error']}"], []))
        return recs
    return post


def _error_record(ctx, batch_id, sha, rel, reasons, pages):
    from ..review import records as R
    rel = rel.replace("\\", "/")
    return {"schema": 1, "hospital": ctx.hospital, "sha256": sha, "part": None, "key": sha, "batch_id": batch_id, "file": rel, "source_folder": rel.rsplit("/", 1)[0] if "/" in rel else "",
            "created_at": now_s(), "status": "unresolved", "reasons": reasons, "primary_reason": "pipeline_error", "flags": [], "resolver": {}, "n_pages": max(pages + [0]), "unsure_pages": pages,
            "pages": [{"page": n, "form_code": None, "form_name": None, "family": None, "blank": False, "title": "", "decided_by": None, "image": R.page_key(sha, n), "identity": None} for n in pages],
            "identity_reads": [], "candidates": []}


def review_stage(ctx, sink_spec, ref_dir, batch_id, filing_dir, prefix, problems, decisions, render_store=None):
    from ..review import cli as RC, records as R
    errs = page_errors(ctx); files = read_jsonl(ctx.files_jsonl)
    rd = ctx.resolve_dir; bf = os.path.join(filing_dir, *prefix.split("/"), "blank_form.jsonl"); recs = []
    maybe = lambda p: p if os.path.isfile(p) else None
    ns = Namespace(resolve_dir=rd, files=ctx.files_jsonl, identity=ctx.identity_jsonl, registry=os.path.join(rd, "registry.csv"), visits=maybe(os.path.join(rd, "visits.csv")), hospital=ctx.hospital,
                   batch_id=batch_id, sink=sink_spec, results=None, doc_results=maybe(os.path.join(rd, "results_docs.jsonl")), blank_forms=maybe(bf), pages=os.path.join(rd, "pages.jsonl"),
                   uid_map=maybe(os.path.join(ref_dir, "uid_map.csv")), dobmob=maybe(os.path.join(ref_dir, "dobmob.csv")), decisions=decisions, only=None, limit=None, render=False,
                   objects=None, objects_bucket=None, resolver_profile=ctx.resolver_profile, records_out=recs,
                   post_records=make_post_records(errs, ctx, batch_id, files, problems))
    import io, contextlib
    with contextlib.redirect_stdout(io.StringIO()): RC.build(ns)
    sink = RC._sink(sink_spec); rendered = 0
    for sha in sorted({r["sha256"] for r in recs}):
        o = next((r["object"] for r in read_jsonl(ctx.ingest_manifest) if r["sha256"] == sha), None)
        if o and os.path.isfile(o):
            with open(o, "rb") as f:
                try: rendered += R.render_pages(sink, sha, f.read())
                except Exception as e: ctx.log(f"review: render {sha[:12]} failed ({type(e).__name__})")
    from collections import Counter
    return {"records": len(recs), "by_primary_reason": dict(Counter(r["primary_reason"] for r in recs)), "pipeline_error_files": len(errs) + len(problems), "pages_rendered": rendered}


# --------------------------------------------------------------------------------------------- the runner
def run_batch(a, inbox, mirror, hooks=None, sleep=time.sleep, log=print):
    """-> (exit code, summary). hooks: {"stage_fns": {...orchestrator stage fns...}, "custom": {"doclevel": fn(ctx), "file"/"review" untouched unless named}} for tests."""
    hooks = hooks or {}; custom = hooks.get("custom") or {}
    batch_id = a.batch; t0 = time.time()
    holder = os.environ.get("CLOUD_RUN_EXECUTION") or uuid.uuid4().hex
    summary = {"batch_id": batch_id, "started_at": now_s(), "status": "running", "stages": {}, "errors": [], "code_version": os.environ.get("GIT_SHA", "unknown")}
    if not acquire_lock(mirror, batch_id, holder):
        log(f"batch {batch_id}: another runner holds the lock; nothing to do"); summary.update(status="busy"); return 0, summary
    ctx = None; prefix = None; work = os.path.join(a.work_dir, batch_id)
    try:
        m = load_manifest(inbox, batch_id); hosp = (m.get("site") or "EHRC").upper()
        if hosp not in HOSPITALS: raise BatchError(f"batch {batch_id}: unknown site {hosp!r}")
        if hosp not in a.hospitals: raise BatchError(f"batch {batch_id}: site {hosp} is not enabled for the pipeline (PIPELINE_HOSPITALS={','.join(a.hospitals)})")
        m["_hospital"] = hosp; summary["hospital"] = hosp
        prefix = f"filing-staging/{hosp.lower()}/batch-{batch_id}"; review_id = f"batch-{batch_id}"
        marks = StageMarkers(mirror, f"pipeline/markers/{batch_id}"); wprefix = f"pipeline/work/{batch_id}/"
        out, objects_dir, ref_dir, filing_dir = (os.path.join(work, x) for x in ("out", "objects", "ref", "filing"))
        for f in a.force: marks.clear_from(f, PIPELINE_STAGES)
        fs = fileset_digest(m); mk0 = marks.get("ingest")
        if mk0 and (mk0.get("info") or {}).get("fileset") != fs and "ingest" not in a.force:
            log("the batch's file set changed since the last run: re-running from ingest"); marks.clear_from("ingest", PIPELINE_STAGES); a.force = ["ingest"] + a.force; summary["fileset_changed"] = True
        if mirror.list(wprefix) and not os.path.isdir(out): log(f"resuming: restoring work dir ({sync_down(mirror, wprefix, out)} files)")
        ref_prefix = fetch_reference(mirror, a.ref_prefix, ref_dir, log); summary["reference_data"] = ref_prefix
        rows, problems = fetch_objects(inbox, mirror, m, objects_dir, log, sleep, a.trust_rel)
        summary["files"] = {"in_batch": len(m.get("files", [])), "to_process": len(rows), "problems": problems}
        os.makedirs(os.path.join(work, "source"), exist_ok=True); src = os.path.join(work, "source", "manifest.jsonl")
        with open(src, "w") as f:
            for r in rows: f.write(json.dumps(r) + "\n")
        routing = RT.load(None if a.routing == LEGACY_ROUTING else a.routing, ref_dir); summary["routing"] = routing.describe(); summary["routing_source"] = "legacy" if a.routing == LEGACY_ROUTING else a.routing
        for st in ("classify", "read", "extract", "identity"):
            if st == "classify" and routing.c10_primary():
                for fp in routing.c10_files():
                    if not os.path.isfile(fp): raise BatchError(f"routing: classify names the c10 adapter but {fp} is missing")
                continue          # an allowed MedGemma primary: C10 cascade in the classify stage
            if st == "read" and routing.read_primary():
                if not os.path.isfile(routing.read_files()): raise BatchError(f"routing: read names the MedGemma reader but {routing.read_files()} is missing")
                continue          # the other allowed MedGemma primary: the reader in the read stage, only with the adapter + thresholds file named (extract / identity stay guarded)
            if routing.stage(st) and routing.primary_uses_medgemma(st): raise BatchError(f"routing: {st} chain {routing.chain(st)} puts a MedGemma backend in the primary path; only shadow mode is wired (MedGemma is a stub)")
        ctx = build_ctx(a, out, hosp, src, objects_dir, ref_dir, filing_dir, prefix, a.max_usd, log); ctx.mirror_store = mirror; ctx.routing = routing
        opus_pre = opus_preflight(routing, hooks, log); summary["opus_fallback"] = opus_pre
        if opus_pre and not opus_pre["available"]: ctx.opus_available = False
        if routing.read_primary(): ctx.readers = [x for x in ctx.readers if x != "bedrock"]      # the old bedrock reader runs Sonnet: not with the MedGemma reader (read_stage also refuses it)
        if not rows: log(f"batch {batch_id}: no processable files")
        skip_sync = lambda rel: False
        for name in PIPELINE_STAGES:
            mk = marks.get(name)
            if mk:
                summary["stages"][name] = {"skipped": "marker", "info": mk.get("info")}; log(f"== {name}: marker, skipped"); continue
            if not rows and name != "ingest": summary["stages"][name] = {"skipped": "no files"}; continue
            ts = time.time(); info = None; attempts = a.attempts if name in MODEL_STAGES else 1
            for k in range(attempts):
                try:
                    info = run_stage(ctx, name, hooks, custom, a, ref_dir, review_id, filing_dir, prefix, problems)
                    break
                except Exception as e:
                    summary["errors"].append({"stage": name, "attempt": k + 1, "error": f"{type(e).__name__}: {e}"[:300]})
                    log(f"== {name} attempt {k + 1}/{attempts} failed: {type(e).__name__}: {str(e)[:200]}")
                    if k + 1 < attempts: sleep(a.backoff * (3 ** k))
                    else: raise
            if name == "ingest": info = dict(info or {}, fileset=fs)
            if name in ("classify", "read") and isinstance(info, dict): info["shadow"] = shadow_pass(ctx, name, hooks)
            if name == "file": publish_filing(mirror, filing_dir, prefix, log)
            sync_up(mirror, out, wprefix)      # everything except the fetched objects (they live outside out/)
            marks.set(name, info if isinstance(info, dict) and len(json.dumps(info, default=str)) < 20000 else {"seconds": round(time.time() - ts, 1)})
            summary["stages"][name] = {"seconds": round(time.time() - ts, 1), "info": _trim(info)}
        summary.update(status="ok")
    except Exception as e:
        summary.update(status="failed"); summary["errors"].append({"stage": "runner", "error": f"{type(e).__name__}: {e}"[:300]})
        log("FAILED: " + "".join(traceback.format_exception_only(type(e), e)).strip())
    finally:
        summary.update(finished_at=now_s(), seconds=round(time.time() - t0, 1))
        if ctx is not None:
            try: summary["counts"] = counts(ctx, filing_dir, prefix); summary["cost"] = cost(ctx)
            except Exception as e: summary["errors"].append({"stage": "summary", "error": f"{type(e).__name__}: {e}"[:200]})
        key = f"{prefix}/run_summary.json" if prefix else f"pipeline/summaries/{batch_id}.json"
        try: mirror.put(key, jdump(summary), "application/json")
        except Exception as e: log(f"could not write {key}: {type(e).__name__}")
        release_lock(mirror, batch_id, holder)
    return (0 if summary["status"] == "ok" else 1), summary


def _trim(info):
    s = json.dumps(info, default=str)
    return info if len(s) < 4000 else {"truncated": True, "keys": sorted(info) if isinstance(info, dict) else None}


def run_stage(ctx, name, hooks, custom, a, ref_dir, review_id, filing_dir, prefix, problems):
    if name == "doclevel": return (custom.get("doclevel") or doclevel_stage)(ctx)
    if name == "review":
        if "review" in custom: return custom["review"](ctx)
        return review_stage(ctx, a.review_sink, ref_dir, review_id, filing_dir, prefix, problems, a.decisions)
    ctx.stages = [name]
    if name == "file":      # a restart keeps the first-run timestamps: bring the previous manifest down first
        prev = os.path.join(filing_dir, *prefix.split("/"), "manifest.jsonl")
        if not os.path.isfile(prev) and ctx.mirror_store.exists(f"{prefix}/manifest.jsonl"): ctx.mirror_store.download(f"{prefix}/manifest.jsonl", prev)
    redo = PIPELINE_STAGES[min(PIPELINE_STAGES.index(f) for f in a.force):] if a.force else []      # --force X: X and every later stage run again (the orchestrator keeps its own done-state)
    ok, st = orchestrator.run(ctx, force=[name] if name in redo else [], hooks=hooks)
    if not ok: raise RuntimeError(st[name].get("error", "stage failed"))
    return st[name].get("info")


def publish_filing(mirror, filing_dir, prefix, log=print):
    """Upload the local filing package to filing-staging/<hosp>/batch-<id>/ (only this prefix is written or pruned)."""
    base = os.path.join(filing_dir, *prefix.split("/"))
    n = sync_up(mirror, base, prefix + "/", skip=lambda rel: rel == "run_summary.json", delete_stale=True)
    log(f"published {n} files to {prefix}/")


def shadow_pass(ctx, stage, hooks):
    """Shadow mode: MedGemma alongside the stage, disagreements logged to out/routing/shadow_<stage>.jsonl, answers never used."""
    be = hooks.get("shadow_backends") or {}; out = ctx.p("routing", f"shadow_{stage}.jsonl")
    if stage == "classify": rows, ans = read_jsonl(ctx.pages_jsonl), (lambda r: r.get("form_code"))
    else: rows, ans = [r for r in read_jsonl(ctx.read_out) if r.get("kind") == "read"], (lambda r: r.get("label"))
    return RT.run_shadow(ctx.routing, stage, rows, ans, be, out)


def backends_used(ctx):
    """Backend (+ version when the routing names one) per page, by stage, for the run summary."""
    ver = lambda st: {RT.parse_name(n)[0]: RT.parse_name(n)[1] for n in ctx.routing.chain(st) if RT.parse_name(n)[1]}
    cls, rd, idn = {}, {}, {}
    for p in read_jsonl(ctx.pages_jsonl): cls[p.get("decided_by")] = cls.get(p.get("decided_by"), 0) + 1
    for r in read_jsonl(ctx.read_out):
        if r.get("kind") == "read": rd[r.get("engine")] = rd.get(r.get("engine"), 0) + 1
    for r in read_jsonl(ctx.identity_jsonl): idn[r.get("engine") or "gemini"] = idn.get(r.get("engine") or "gemini", 0) + 1
    pg = read_jsonl(ctx.pages_jsonl); c10 = None
    if any(p.get("backend_used") for p in pg):
        why = {}
        for p in pg:
            if p.get("fallback_reason"): why[p["fallback_reason"]] = why.get(p["fallback_reason"], 0) + 1
        n = sum(1 for p in pg if p.get("backend_used") == "medgemma_c10"); c10 = {"pages": len(pg), "decided_by_medgemma": n, "fell_back_to_pipeline": len(pg) - n, "fallback_share": round((len(pg) - n) / len(pg), 4) if pg else None, "fallback_reasons": why}
    mread = None
    try: mread = (json.load(open(ctx.read_summary)) or {}).get("medgemma_reader")
    except (OSError, ValueError): pass
    return {"classify": {"pages_by_backend": cls, "versions": ver("classify"), "c10": c10}, "read": {"pages_by_backend": rd, "versions": ver("read"), "medgemma_reader": mread}, "identity": {"files_by_backend": idn, "versions": ver("identity")},
            "routing_digest": ctx.routing.digest, "routing_version": ctx.routing.version}


def counts(ctx, filing_dir, prefix):
    c = {"backends": backends_used(ctx)}
    c["pages"] = len(read_jsonl(ctx.pages_jsonl)); c["pages_by_decider"] = {}
    for p in read_jsonl(ctx.pages_jsonl): c["pages_by_decider"][p.get("decided_by")] = c["pages_by_decider"].get(p.get("decided_by"), 0) + 1
    c["read_pending"] = len(read_jsonl(ctx.read_pending))
    try: s = json.load(open(os.path.join(filing_dir, *prefix.split("/"), "summary.json"))); c["filing"] = {k: s.get(k) for k in ("documents", "files", "pages", "linked", "linked_pct", "by_status", "ip_events")}
    except (OSError, ValueError): pass
    return c


def cost(ctx):
    led = LG.for_ctx(ctx)
    return {"cap_usd": ctx.max_usd, "estimated_usd": round(led.spent(), 4), "by_stage": led.by_stage(), "note": "estimate: stages without their own meter are charged at LG.EST per call"}


def make_stores(a):
    if a.local_root: return LocalStore(os.path.join(a.local_root, "inbox")), LocalStore(os.path.join(a.local_root, "mirror"))
    return GcsStore(a.inbox_bucket), GcsStore(a.mirror_bucket)


LEGACY_ROUTING = "legacy"      # ROUTING_CONFIG=legacy (or --routing legacy) = the pre-MedGemma behaviour: ref/<prefix>/routing.yaml if present, else classifier/run/routing.default.yaml (rollback, one env change)
DEFAULT_ROUTING = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "routing", "mrd-live.yaml"))      # production default (V 18 Dec): MedGemma classify (C10) + MedGemma read + Opus <= 5% per stage, no Sonnet


def opus_preflight(routing, hooks, log=print):
    """Does the Opus fallback have Bedrock access? Only asked when the routing sends pages to Opus. Logs "opus fallback unavailable" ONCE; the verdict goes to the run summary. -> dict | None (no Opus in this routing)."""
    uses = bool(routing.c10_primary() and (routing.c10 or {}).get("fallback") == "opus") or bool(routing.read_primary() and (routing.read_cfg() or {}).get("fallback", "opus") == "opus")
    if not uses: return None
    from . import opus_check
    r = (hooks.get("opus_check") or opus_check.check)()
    if not r["available"]: log(f"{opus_check.MESSAGE} ({r['mode']}: {r['reason']}): pages MedGemma is unsure of stay low-confidence / unresolved and go to review")
    return r


def parser():
    e = os.environ.get
    p = argparse.ArgumentParser(prog="python -m classifier.run.batch", description=__doc__.split("\n")[0])
    p.add_argument("--batch", required=True, help="upload batch id (inbox/batches/<id>/manifest.json in the inbox bucket)")
    p.add_argument("--inbox-bucket", default=e("INBOX_BUCKET", "clinical-infra-mrd-inbox")); p.add_argument("--mirror-bucket", default=e("MIRROR_BUCKET", "clinical-infra-mrd-drive-mirror"))
    p.add_argument("--ref-prefix", default=e("REF_PREFIX"), help="reference-data prefix in the mirror bucket (default: the one named by ref/LATEST)")
    p.add_argument("--work-dir", default=e("WORK_DIR", "/tmp/pipeline")); p.add_argument("--max-usd", type=float, default=float(e("PIPELINE_MAX_USD", "25")), help="cap on paid model calls for this batch")
    p.add_argument("--hospitals", default=e("PIPELINE_HOSPITALS", "EHRC")); p.add_argument("--attempts", type=int, default=int(e("STAGE_ATTEMPTS", "3"))); p.add_argument("--backoff", type=float, default=float(e("STAGE_BACKOFF_S", "20")))
    p.add_argument("--force", default="", help="comma list of stages to redo (their markers and every later marker are cleared)")
    p.add_argument("--decisions", default=e("DECISIONS", "gs://clinical-infra-mrd-drive-mirror/review/decisions/"), help="human review decisions the resolver reads (dir or gs:// prefix); 'none' = without")
    p.add_argument("--local-root", help="local end-to-end: <root>/inbox and <root>/mirror stand in for the two buckets (no GCS)")
    p.add_argument("--routing", default=e("ROUTING_CONFIG") or DEFAULT_ROUTING, help="routing yaml (default: routing/mrd-live.yaml = MedGemma classify + read, Opus <= 5% per stage). 'legacy' = the old default (ref/<prefix>/routing.yaml if present, else classifier/run/routing.default.yaml)")
    p.add_argument("--trust-rel", action="store_true", help="tests only: use the manifest's own `rel` (Drive path) as the object key; production never does")
    p.add_argument("--seed-dir"); p.add_argument("--identity-cache"); p.add_argument("--max-lanes-glob")      # cached model outputs for an offline reproduction run
    return p


BATCH_RE = re.compile(r"^B\d{8}-[A-Z2-7]{6}$")      # the upload tool's batch id (upload/batches.py); also keeps ids out of path / key tricks


def ensure_aws_profiles(env=os.environ, home=None):
    """Container start-up: the readers use the AWS profile `page-classifier` (and `bedrock`). Write them from the env keys Secret Manager injects (no file ships in the image). -> True if written."""
    if not (env.get("AWS_ACCESS_KEY_ID") and env.get("AWS_SECRET_ACCESS_KEY")): return False
    d = os.path.join(home or os.path.expanduser("~"), ".aws"); os.makedirs(d, mode=0o700, exist_ok=True)
    cred = "".join(f"[{p}]\naws_access_key_id = {env['AWS_ACCESS_KEY_ID']}\naws_secret_access_key = {env['AWS_SECRET_ACCESS_KEY']}\n" + (f"aws_session_token = {env['AWS_SESSION_TOKEN']}\n" if env.get("AWS_SESSION_TOKEN") else "") for p in ("page-classifier", "bedrock"))
    conf = "".join(f"[profile {p}]\nregion = ap-south-1\n" for p in ("page-classifier", "bedrock"))
    for name, body in (("credentials", cred), ("config", conf)):
        fd = os.open(os.path.join(d, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f: f.write(body)
    return True


def main(argv=None, hooks=None, sleep=time.sleep):
    a = parser().parse_args(argv)
    if not BATCH_RE.match(a.batch): raise SystemExit(f"bad batch id {a.batch!r} (expected B<yyyymmdd>-<6 chars>)")
    if not a.local_root: ensure_aws_profiles()
    a.hospitals = [h.strip().upper() for h in a.hospitals.split(",") if h.strip()]
    a.force = [x.strip() for x in a.force.split(",") if x.strip()]
    bad = [x for x in a.force if x not in PIPELINE_STAGES]
    if bad: raise SystemExit(f"unknown stage(s) {bad}; choose from {PIPELINE_STAGES}")
    if a.decisions.lower() == "none": a.decisions = None
    a.review_sink = os.path.join(a.local_root, "mirror") if a.local_root else f"gs://{a.mirror_bucket}"
    if a.local_root and a.decisions and a.decisions.startswith("gs://"): a.decisions = None
    inbox, mirror = make_stores(a)
    rc, summary = run_batch(a, inbox, mirror, hooks=hooks, sleep=sleep, log=lambda s: print(s, flush=True))
    print(json.dumps({k: summary.get(k) for k in ("batch_id", "status", "hospital", "seconds", "counts", "cost")}, default=str), flush=True)
    return rc


if __name__ == "__main__": sys.exit(main())
