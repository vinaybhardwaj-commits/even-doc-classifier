"""Stages `route` and `classify`: wrap classifier.pipeline in ctx.work. Model calls (titles, panel, escalate) only when ctx.max_usd > 0."""
import collections, csv, json, os, shutil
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


def run_classify(ctx, backends=None, predict=None, jpeg=None, sleep=None, **_):
    from classifier.pipeline import cli as PC
    C, P = _paths(ctx); paid = ctx.max_usd > 0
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
    info["pages"] = write_pages(ctx, C, P, final, paid, capped)
    return info


def write_pages(ctx, C, P, final, paid, capped=False):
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
                     "pulse_class": c.get("pulse_class"), "decided_by": dec, "blank": blank.get(i), "vendor": vendor.get(sha), "catalogue_version": label}); cnt[dec] += 1
    write_jsonl_atomic(ctx.pages_jsonl, rows)
    return {"pages": len(rows), "decided_by": dict(cnt)}
