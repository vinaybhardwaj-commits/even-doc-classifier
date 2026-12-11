"""resolve stage: filter registry/visits to the hospital, run `classifier.resolver run-batch` as a subprocess; skip when inputs unchanged."""
import csv, hashlib, json, os, subprocess, sys
from .config import read_jsonl, write_jsonl_atomic
from .folders import folder_flags
from .identity_stage import resolver_env, spent_usd


def filter_csv(src, dst, uid, col="hospital_uid"):
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    n = 0
    with open(src, newline="", encoding="utf-8") as f, open(dst, "w", newline="", encoding="utf-8") as g:
        rd = csv.DictReader(f)
        w = csv.DictWriter(g, fieldnames=rd.fieldnames); w.writeheader()
        for r in rd:
            if (r.get(col) or "").strip() == uid: w.writerow(r); n += 1
    return n


def pages_file(ctx):
    """resolver pages rows (page 1-based) at resolve/pages.jsonl"""
    rows = [{"sha256": p["sha256"], "page": int(p["page"]) + 1, "form_code": p.get("form_code", ""), "form_name": p.get("form_name", ""),
             "family": p.get("family", ""), "pulse_class": p.get("pulse_class", ""), "decided_by": p.get("decided_by", ""), "blank": bool(p.get("blank"))}
            for p in read_jsonl(ctx.pages_jsonl)]
    path = ctx.p("resolve", "pages.jsonl")
    write_jsonl_atomic(path, rows)
    return path, len(rows)


def hints_file(ctx):
    """resolve/folder_hints.jsonl {sha256, hints}: recorded for the resolver as weak corroboration only; never an anchor."""
    rows = [{"sha256": f["sha256"], "hints": f.get("folder_hints") or []} for f in read_jsonl(ctx.files_jsonl) if f.get("folder_hints")]
    path = ctx.p("resolve", "folder_hints.jsonl")
    write_jsonl_atomic(path, rows)
    return path, len(rows)


def write_flags(ctx):
    flags = folder_flags(read_jsonl(ctx.files_jsonl), read_jsonl(ctx.p("resolve", "results.jsonl")))
    path = ctx.p("resolve", "folder_flags.json")
    tmp = path + ".tmp"
    json.dump(flags, open(tmp, "w"), indent=1)
    os.replace(tmp, path)
    return flags


def prepare(ctx):
    """filtered registry/visits + pages; -> dict of absolute paths"""
    if not ctx.registry: raise RuntimeError("resolve needs ctx.registry (--registry)")
    reg, vis = ctx.p("resolve", "registry.csv"), ctx.p("resolve", "visits.csv")
    nreg = filter_csv(ctx.registry, reg, ctx.uid)
    nvis = filter_csv(ctx.visits, vis, ctx.uid) if ctx.visits else None
    pg, npg = pages_file(ctx)
    return {"registry": reg, "visits": vis if ctx.visits else None, "pages": pg}, {"registry_rows": nreg, "visits_rows": nvis, "pages": npg}


def _sha_of(paths, extra):
    h = hashlib.sha256()
    for p in paths:
        if p and os.path.exists(p): h.update(open(p, "rb").read())
        h.update(b"|")
    h.update(extra.encode())
    return h.hexdigest()


def _flag_info(ctx, info):
    f = write_flags(ctx)
    info["misfiled_copies"] = len(f["misfiled_copies"]); info["hint_disagree_rate"] = f["hint"]["disagree_rate"]


def run(ctx):
    info = {}
    paths, counts = prepare(ctx); info.update(counts)
    info["folder_hints"] = hints_file(ctx)[1]
    info["resolver_unsupported"] = "folder_hints.jsonl written; resolver run-batch has no flag for it"
    offline = ctx.resolver_offline
    remaining = ctx.max_usd - spent_usd(ctx)
    if not offline and remaining <= 0: offline = True; info["forced_offline"] = "no budget"
    cap = round(max(min(5.0, remaining), 0.0), 4) if not offline else 0.0
    res = ctx.p("resolve", "results.jsonl")
    sig = _sha_of([ctx.files_jsonl, ctx.identity_jsonl, paths["registry"], paths["visits"], paths["pages"]], f"offline={offline}")
    shaf, prog = ctx.p("resolve", "inputs.sha"), ctx.p("resolve", "progress.json")
    complete = True
    if os.path.exists(prog):
        try: complete = bool(json.load(open(prog)).get("complete", True))
        except ValueError: complete = False
    if os.path.exists(res) and os.path.exists(shaf) and open(shaf).read().strip() == sig and complete:
        info["skipped"] = "inputs unchanged"
        info["results"] = len(read_jsonl(res)); _flag_info(ctx, info); return info
    env, cwd = resolver_env(ctx)
    A = os.path.abspath
    cmd = [sys.executable, "-m", "classifier.resolver", "run-batch", "--files", A(ctx.files_jsonl), "--identity", A(ctx.identity_jsonl),
           "--registry", A(paths["registry"]), "--out-dir", A(ctx.resolve_dir), "--pages", A(paths["pages"])]
    if paths["visits"]: cmd += ["--visits", A(paths["visits"])]
    if offline: cmd += ["--offline"]
    else: cmd += ["--cap-usd", str(cap)]
    with open(ctx.p("resolve", "run.log"), "a") as lg:
        lg.write("$ " + " ".join(cmd) + "\n"); lg.flush()
        cp = subprocess.run(cmd, env=env, cwd=cwd, stdout=lg, stderr=subprocess.STDOUT)
    info["rc"] = cp.returncode
    if cp.returncode not in (0, 3) or not os.path.exists(res):
        raise RuntimeError(f"resolver run-batch failed (rc={cp.returncode}); see {ctx.p('resolve', 'run.log')}")
    if cp.returncode == 3: info["cap_reached"] = True
    open(shaf, "w").write(sig)
    info["results"] = len(read_jsonl(res)); info["offline"] = offline; info["cap_usd"] = cap
    try: info["cost_usd"] = float(json.load(open(ctx.p("resolve", "state", "cost.json"))).get("usd", 0))
    except (OSError, ValueError): pass
    _flag_info(ctx, info)
    return info
