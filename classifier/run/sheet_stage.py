"""sheet stage: patient sheet (Pages / Patients / Unlinked / Method) via `classifier.resolver sheet`."""
import os, subprocess, sys
from .identity_stage import resolver_env
from . import resolve_stage as R


def run(ctx):
    res = ctx.p("resolve", "results.jsonl")
    if not os.path.exists(res): raise RuntimeError("sheet needs resolve/results.jsonl: run the resolve stage first")
    paths, _ = R.prepare(ctx)
    env, cwd = resolver_env(ctx)
    A = os.path.abspath
    os.makedirs(os.path.dirname(A(ctx.sheet_xlsx)), exist_ok=True)
    cmd = [sys.executable, "-m", "classifier.resolver", "sheet", "--results", A(res), "--files", A(ctx.files_jsonl), "--pages", A(paths["pages"]),
           "--identity", A(ctx.identity_jsonl), "--registry", A(paths["registry"]), "--out", A(ctx.sheet_xlsx)]
    if paths["visits"]: cmd += ["--visits", A(paths["visits"])]
    with open(ctx.p("sheet", "run.log"), "w") as lg:
        cp = subprocess.run(cmd, env=env, cwd=cwd, stdout=lg, stderr=subprocess.STDOUT)
    if cp.returncode != 0 or not os.path.exists(ctx.sheet_xlsx):
        raise RuntimeError(f"resolver sheet failed (rc={cp.returncode}); see {ctx.p('sheet', 'run.log')}")
    return {"xlsx": ctx.sheet_xlsx, "rc": cp.returncode}
