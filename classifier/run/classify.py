"""Stages `route` and `classify`: wrap classifier.pipeline in ctx.work. Model calls (titles, panel, escalate) only when ctx.max_usd > 0."""
import collections, contextlib, csv, json, os, shutil
from .config import read_jsonl, write_jsonl_atomic
from . import sources, student_gate, catalogue_learn, ledger as LG


class NoSpendBackends:
    """Stand-in when max_usd == 0: any attempt to reach GCS-less/paid services fails loudly instead of spending."""
    def _no(self, *a, **k): raise RuntimeError("paid model call attempted with --max-usd 0")
    download = title_call = model_caller = proposal_client = check_session = _no


class LocalBackends:
    """download(object, dest): link/copy from objects_dir/<sha256>[.ext], or from an absolute local path (directory sources). No network."""
    def __init__(self, objects_dir): self.dir = objects_dir
    def download(self, object_name, dest):
        src = object_name if os.path.isabs(object_name) else None
        if src is None:
            sha = os.path.basename(object_name).split(".")[0]
            cands = [os.path.join(self.dir, sha)] + ([os.path.join(self.dir, f) for f in sorted(os.listdir(self.dir)) if f.startswith(sha + ".")] if self.dir and os.path.isdir(self.dir) else [])
            src = next((c for c in cands if os.path.isfile(c)), None)
        if not src or not os.path.isfile(src): raise FileNotFoundError(object_name)
        tmp = dest + ".part"
        try: os.symlink(os.path.abspath(src), tmp)
        except OSError: shutil.copyfile(src, tmp)
        os.replace(tmp, dest)


class _Mixed:
    """Local files first (objects_dir or absolute paths), GCS (real backends) for the rest."""
    def __init__(self, local, real): self.local, self.real = local, real
    def download(self, o, d):
        try: self.local.download(o, d)
        except FileNotFoundError: self.real.download(o, d)
    def __getattr__(self, n): return getattr(self.real, n)


class Metered:
    """Wraps a backend: every paid call first reserves its EST cost on a ledger Gate; past the allowance it raises Capped (no call is made)."""
    def __init__(self, be, gate): self._be, self._gate = be, gate
    def __getattr__(self, n): return getattr(self._be, n)
    def title_call(self, region, png):
        self._gate.take(LG.EST["title"]); return self._be.title_call(region, png)
    def model_caller(self, name, role="classify"):
        call = self._be.model_caller(name, role); usd = LG.EST["sonnet_call" if name == "sonnet" else "opus_call" if name == "opus" else "panel_cheap_call"]
        def metered(*a, **k): self._gate.take(usd); return call(*a, **k)
        return metered


def make_backends(ctx, paid=False):
    from classifier.pipeline.backends import RealBackends
    kw = {"bucket": sources.gcs_bucket(ctx.source)} if sources.gcs_bucket(ctx.source) else {}
    if ctx.objects_dir or (ctx.source and os.path.isdir(ctx.source)): return LocalBackends(ctx.objects_dir) if not paid else _Mixed(LocalBackends(ctx.objects_dir), RealBackends(**kw))
    return RealBackends(**kw)


def _paths(ctx):
    from classifier.pipeline import common as C
    return C, C.Paths(ctx.work, ctx.hospital)


def run_route(ctx, backends=None, router=None, **_):
    from classifier.pipeline import cli as PC
    be = backends or make_backends(ctx)
    os.makedirs(ctx.work, exist_ok=True)
    info = PC.run(ctx.work, manifest=ctx.ingest_manifest, stages=["fetch", "route"], backends=be, router=router, log=ctx.log, hospital=ctx.hospital)
    return info


def seed(ctx, C, P):
    """Copy ok title/panel rows for page ids present in this run from ctx.seed_dir; never overwrite an id that already has a good row."""
    if not ctx.seed_dir: return {}
    ids = set(C.page_ids(P.pages)); n = {}
    files = [("titles.jsonl", P.titles)]
    pd = os.path.join(ctx.seed_dir, "panel")
    if os.path.isdir(pd): files += [(os.path.join("panel", f), os.path.join(P.panel_dir, f)) for f in sorted(os.listdir(pd)) if f.startswith("cls_") and f.endswith(".jsonl")]
    for rel, dst in files:
        have = C.ok_ids(dst); add = [r for r in C.read_jsonl(os.path.join(ctx.seed_dir, rel)) if "error" not in r and r.get("id") in ids and r["id"] not in have]
        if add:
            with C.JsonlWriter(dst) as w:
                for r in add: w.write(r)
        n[rel] = len(add)
    return n


def catalogue_info(ctx=None):
    """form_code -> row of the active catalogue version (newest in ctx.catalogue_dir, else the repo base catalogue)."""
    from title_map import CAT_CSV
    path = catalogue_learn.active(ctx)[0] if ctx is not None else CAT_CSV
    return {r["form_code"]: r for r in reversed(list(csv.DictReader(open(path))))}


def apply_student(ctx, C, P, predict=None):
    if not ctx.student: return {}
    if predict is None:
        if not ctx.student_run: raise SystemExit("--student needs --student-run")
        predict = student_gate.onnx_predictor(ctx.student_run)
    cat = catalogue_info(ctx)
    gate = student_gate.StudentGate(predict, student_gate.load_thresholds(ctx.student_thresholds), {k: v["family"] for k, v in cat.items()})
    cache_path = ctx.p("classify", "student_pred.jsonl"); cache = {r["id"]: r for r in read_jsonl(cache_path)}
    pages = C.page_ids(P.pages); t2 = [i for i in open(P.tier2).read().split() if i in pages] if os.path.exists(P.tier2) else []
    for i in t2:
        if i not in cache: p = predict(pages[i]); cache[i] = {"id": i, "form_code": p[0], "conf": float(p[1])}
    write_jsonl_atomic(cache_path, [cache[i] for i in sorted(cache)])
    decided = {}
    for i in t2:
        c = cache[i]; code, conf = c["form_code"], c["conf"]
        if code and not str(code).startswith("RARE_") and conf >= gate.threshold(code): decided[i] = c
    keep = [i for i in t2 if i not in decided]
    open(P.tier2, "w").write("\n".join(keep) + ("\n" if keep else ""))
    write_jsonl_atomic(ctx.p("classify", "student.jsonl"), [decided[i] for i in sorted(decided)])
    return {"tier2": len(t2), "decided": len(decided), "rare_or_low": len(t2) - len(decided)}


def _paid_stage(ctx, C, P, led, info, name, stage, unit_usd, units, be, kw):
    """Run one paid pipeline stage under a ledger gate: `units` calls are planned, only what the ledger affords runs, the rest stays pending (info[name].capped)."""
    from classifier.pipeline import cli as PC
    afford = led.afford(unit_usd, units); gate = LG.Gate(led, "classify." + name); orig = kw.get("sleep") or __import__("time").sleep
    k = dict(kw, backends=Metered(be, gate), sleep=lambda s: None if gate.capped else orig(s))
    PC.run(ctx.work, stages=[stage], **k)
    used = gate.charge()
    info[name] = {"planned_calls": units, "affordable_calls": afford, "calls": gate.calls, "usd_est": round(used, 6), "capped": gate.capped}
    return gate.capped


@contextlib.contextmanager
def pages_view(P, keep):
    """The pipeline stages enumerate routed/pages; show them only the pages the cascade handed back. The real directory is parked as pages_all and restored on exit (also after a crash: a leftover pages_all is restored first)."""
    full = P.pages + "_all"
    if os.path.isdir(full):
        if os.path.isdir(P.pages): shutil.rmtree(P.pages)
        os.rename(full, P.pages)
    names = {i: os.path.basename(p) for i, p in __import__("classifier.pipeline.common", fromlist=["x"]).page_ids(P.pages).items()}
    os.rename(P.pages, full); os.makedirs(P.pages)
    try:
        for i in keep:
            if i in names: os.symlink(os.path.abspath(os.path.join(full, names[i])), os.path.join(P.pages, names[i]))
        yield
    finally:
        shutil.rmtree(P.pages, ignore_errors=True); os.rename(full, P.pages)


def c10_cascade(ctx, C, P, c10=None, opus=None, paid=False):
    """C10 first pass when the routing names the c10 adapter for classify. -> (rows {id: row} | None, info). `c10` = injected backend (tests / proof); else the deployed Modal app."""
    from . import c10 as K
    rt = getattr(ctx, "routing", None)
    if rt is None or not rt.c10_primary(): return None, {}
    cfg = rt.c10; tpath, spath = rt.c10_files(); thr = K.Thresholds.load(tpath); pages = C.page_ids(P.pages)
    if c10 is None:
        c10 = K.ModalC10(cfg["key"], K.system_prompt(spath), gpu=cfg.get("gpu", "A100"), app=cfg.get("app", "mrd-medgemma"), batch=cfg.get("batch", 32), concurrency=cfg.get("concurrency", 4),
                         timeout_s=cfg.get("timeout_s", 900), log=ctx.log)
    rows = K.cascade(pages, c10, thr, cache_path=ctx.p("classify", "c10.jsonl"), log=ctx.log); gate = None; mode = cfg.get("fallback", "pipeline")
    if mode == "opus":
        if opus is None and getattr(ctx, "opus_available", True) is False:
            from .opus_check import UnavailableOpus; opus = UnavailableOpus()      # startup check failed (no Bedrock access yet): UNSURE pages stay low-confidence C10 / unresolved
        if opus is None:
            from .opus_blind import OpusBlind
            before = None
            if paid:
                led = LG.sync(ctx); gate = LG.Gate(led, "classify.opus_blind"); before = lambda: gate.take(LG.EST["opus_call"])
            else: before = lambda: (_ for _ in ()).throw(RuntimeError("paid model call attempted with --max-usd 0"))      # no budget: Opus pages stay low-confidence MedGemma / unresolved
            opus = OpusBlind(before_call=before)
        rows = K.apply_opus(rows, pages, opus, float(cfg.get("max_fallback_share", 0.05)), cache_path=ctx.p("classify", "opus_blind.jsonl"))
    return rows, dict(K.summarize(rows, c10 if hasattr(c10, "stats") else None, thr), adapter=cfg["adapter"], key=cfg["key"], thresholds=os.path.basename(tpath), fallback=mode, opus_usd_est=round(gate.used, 4) if gate else None)


def run_classify(ctx, backends=None, predict=None, jpeg=None, sleep=None, c10=None, opus=None, **_):
    C, P = _paths(ctx); paid = ctx.max_usd > 0
    crow, cinfo = c10_cascade(ctx, C, P, c10, opus, paid)
    if crow is None: decided = set(); info, capped = _run_pipeline(ctx, C, P, paid, backends, predict, sleep)
    elif cinfo.get("fallback") == "opus":          # no pipeline at all: C10 -> Opus blind -> (low-confidence C10 | unresolved)
        decided = {i for i, r in crow.items() if r["form_code"]}; info, capped = {"seeded": {}, "catalogue_version": catalogue_learn.active(ctx)[1], "spend": {}, "capped": False, "pipeline": "not run (opus fallback)"}, False
        write_jsonl_atomic(P.final, []); info["c10"] = cinfo
    else:
        decided = {i for i, r in crow.items() if r["backend_used"] == "medgemma_c10"}
        with pages_view(P, [i for i in crow if i not in decided]): info, capped = _run_pipeline(ctx, C, P, paid, backends, predict, sleep)       # the pipeline only sees the pages C10 handed back
        info["c10"] = cinfo
    from classifier.pipeline import common as C2
    final = [r for r in C2.read_jsonl(P.final) if r["id"] not in decided]      # a C10-decided page never keeps a (seeded / stale) pipeline row
    for i in sorted(decided):
        sha, idx = C.split_id(i); final.append({"id": i, "sha256": sha, "page": idx, "form_code": crow[i]["form_code"], "decided_by": crow[i]["backend_used"], "agreement": lowconf_agreement(crow[i])})
    final.sort(key=lambda r: r["id"]); write_jsonl_atomic(P.final, final)
    info["pages"] = write_pages(ctx, C, P, final, paid, capped, crow=crow)
    return info


LOWCONF_AGREEMENT = 0.5      # < file_stage.LOW_AGREEMENT (0.6): a page C10 was not sure of (kept as its own answer, Opus unavailable / past the cap / unsure) always lands in the review queue


def lowconf_agreement(r):
    """agreement stored for a page: C10's confidence, but a medgemma_c10_lowconf page is capped below the review bar (its confidence can exceed 0.6 and still be under its code's own threshold)."""
    c = r.get("medgemma_conf")
    if r.get("backend_used") == "medgemma_c10_lowconf": return min(c, LOWCONF_AGREEMENT) if isinstance(c, (int, float)) else LOWCONF_AGREEMENT
    return c


def _run_pipeline(ctx, C, P, paid, backends, predict, sleep):
    from classifier.pipeline import cli as PC
    be = (backends or make_backends(ctx, paid=True)) if paid else NoSpendBackends()
    kw = {"backends": be, "log": ctx.log, "hospital": ctx.hospital}
    if sleep: kw["sleep"] = sleep
    info = {"seeded": seed(ctx, C, P), "catalogue_version": catalogue_learn.active(ctx)[1], "spend": {}}
    led = LG.sync(ctx) if paid else None; capped = False
    if paid:
        ok = C.ok_ids(P.titles); todo = len([i for i in C.page_ids(P.pages) if i not in ok])
        capped |= _paid_stage(ctx, C, P, led, info["spend"], "titles", "titles", LG.EST["title"], todo, be, kw)
    with catalogue_learn.use(ctx): PC.run(ctx.work, stages=["tier"], **kw)
    info["student"] = apply_student(ctx, C, P, predict)
    if paid:
        from classifier.pipeline import stages as S
        t2 = S.read_ids(P.tier2); done = sum(len(C.ok_ids(P.model_out(m)) & set(t2)) for m in C.CHEAP)
        capped |= _paid_stage(ctx, C, P, led, info["spend"], "panel", "panel", LG.EST["panel_cheap_call"], len(t2) * len(C.CHEAP) - done, be, kw)
        V = S.votes(P, C.CHEAP); esc = [i for i in t2 if S.top(V, C.CHEAP, i)[1] < C.CHEAP_AGREE]
        capped |= _paid_stage(ctx, C, P, led, info["spend"], "escalate", "escalate", LG.EST["sonnet_call"] + LG.EST["opus_call"], len(esc), be, kw)
    info["capped"] = capped
    PC.run(ctx.work, stages=["assemble"], **kw)
    stu = read_jsonl(ctx.p("classify", "student.jsonl")) if ctx.student else []
    final = C.read_jsonl(P.final)
    if stu:
        have = {r["id"] for r in final}
        for c in stu:
            if c["id"] in have: continue
            sha, idx = C.split_id(c["id"])
            final.append({"id": c["id"], "sha256": sha, "page": idx, "form_code": c["form_code"], "decided_by": "student", "agreement": round(c["conf"], 3)})
        final.sort(key=lambda r: r["id"]); write_jsonl_atomic(P.final, final)
    return info, capped


def write_pages(ctx, C, P, final, paid, capped=False, crow=None):
    cat = catalogue_info(ctx); by = {r["id"]: r for r in final}
    vendor = {r["sha256"]: r.get("vendor") for r in read_jsonl(ctx.ingest_manifest)}
    blank = {r["id"]: r.get("blank") for r in C.read_jsonl(os.path.join(ctx.work, "blank.jsonl"))}
    rows, cnt = [], collections.Counter(); label = catalogue_learn.active(ctx)[1]
    for i, path in sorted(C.page_ids(P.pages).items()):
        sha, idx = C.split_id(i); f = by.get(i); code = f.get("form_code") if f else None
        if code: dec = f["decided_by"]
        elif capped or not paid: dec = "pending_model"                  # no model ran (or the run cap stopped it): the page is waiting for one
        else: dec = "unresolved"
        c = cat.get(code) or {}
        rows.append({"id": i, "sha256": sha, "page": idx, "path": path, "form_code": code, "form_name": c.get("form_name"), "family": c.get("family"),
                     "pulse_class": c.get("pulse_class"), "decided_by": dec, "blank": blank.get(i), "vendor": vendor.get(sha), "catalogue_version": label, **cascade_fields(crow, i)}); cnt[dec] += 1
    write_jsonl_atomic(ctx.pages_jsonl, rows)
    return {"pages": len(rows), "decided_by": dict(cnt)}


def cascade_fields(crow, i):
    """Per-page C10 audit columns (None everywhere when the cascade is off)."""
    if crow is None: return {"backend_used": None, "medgemma_code": None, "medgemma_conf": None, "fallback_reason": None}
    r = crow.get(i) or {}
    return {"backend_used": r.get("backend_used"), "medgemma_code": r.get("medgemma_code"), "medgemma_conf": r.get("medgemma_conf"), "fallback_reason": r.get("fallback_reason")}
