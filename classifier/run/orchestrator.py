"""Runs the stages in STAGES order, recording each in ctx.state. Re-running the same command resumes (done stages skipped); force=[stage] reruns."""
import importlib, json, os, time
from .config import STAGES
from . import ledger as LG

EXTERNAL = {"read": "read_stage", "identity": "identity_stage", "resolve": "resolve_stage", "sheet": "sheet_stage", "report": "report_stage", "file": "file_stage"}


def load_state(ctx):
    try: return json.load(open(ctx.state))
    except (OSError, ValueError): return {}


def save_state(ctx, st):
    os.makedirs(os.path.dirname(os.path.abspath(ctx.state)), exist_ok=True)
    tmp = ctx.state + ".tmp"; json.dump(st, open(tmp, "w"), indent=1); os.replace(tmp, ctx.state)


def _ledger_info(ctx, st, name=None):
    """Whole-run spend by stage in state["ledger"] (cap, spent, remaining, by_stage); refreshed after every stage, also a failed one."""
    led = LG.sync(ctx) if ctx.max_usd > 0 else LG.for_ctx(ctx)
    st["ledger"] = {"cap_usd": ctx.max_usd, "spent_usd": round(led.spent(), 6), "remaining_usd": round(led.remaining(), 6), "by_stage": led.by_stage()}


def stage_fn(name, hooks):
    if name in (hooks.get("stage_fns") or {}): return hooks["stage_fns"][name]
    from . import sources, classify, novelty_report
    if name == "ingest": return lambda c: sources.run(c, gcs_read=hooks.get("gcs_read"))
    if name == "route": return lambda c: classify.run_route(c, backends=hooks.get("backends"), router=hooks.get("router"))
    if name == "classify": return lambda c: classify.run_classify(c, backends=hooks.get("backends"), predict=hooks.get("predict"), jpeg=hooks.get("jpeg"), sleep=hooks.get("sleep"), c10=hooks.get("c10"), opus=hooks.get("opus"))
    if name == "novelty": return lambda c: novelty_report.run(c, backends=hooks.get("backends"))
    mod = f"classifier.run.{EXTERNAL[name]}"
    try: m = importlib.import_module(mod)
    except ImportError as e: raise RuntimeError(f"stage '{name}' needs module {mod}, which is not available: {e}")
    return m.run


def run(ctx, force=(), hooks=None):
    """-> (ok, state). Stops at the first failing stage (error recorded in state)."""
    hooks = hooks or {}; bad = [s for s in list(force) + list(ctx.stages) if s not in STAGES]
    if bad: raise SystemExit(f"unknown stage(s): {bad}; choose from {STAGES}")
    os.makedirs(ctx.out, exist_ok=True); st = load_state(ctx)
    for name in [s for s in STAGES if s in ctx.stages]:
        if st.get(name, {}).get("done") and name not in force: ctx.log(f"== {name}: done earlier, skipped"); continue
        ctx.log(f"== {name}"); t0 = time.time()
        try:
            info = stage_fn(name, hooks)(ctx) or {}
        except (Exception, SystemExit) as e:
            st[name] = {"done": False, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "error": f"{type(e).__name__}: {e}"[:500]}
            _ledger_info(ctx, st, name); save_state(ctx, st); ctx.log(f"== {name} FAILED: {st[name]['error']}"); return False, st
        st[name] = {"done": True, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "info": info, "seconds": round(time.time() - t0, 1)}
        _ledger_info(ctx, st, name)
        save_state(ctx, st); ctx.log(f"== {name} done")
    return True, st
