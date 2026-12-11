"""identity stage: build ctx.identity_jsonl (classifier.identity.extract schema) from reads, cache, then (capped) Gemini extract."""
import json, os, subprocess, sys
from .config import read_jsonl, write_jsonl_atomic
from . import ledger as LG

GEMINI_USD_PER_PAGE = 0.002
FIELDS = ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date")


def _val(x):
    if isinstance(x, dict) and "value" in x: x = x["value"]
    if x is None: return ""
    return x if isinstance(x, str) else str(x)


def _ident(d):
    return {k: _val((d or {}).get(k)) for k in FIELDS}


def _score(r): return sum(bool(r.get(k)) for k in FIELDS)


def rows_from_reads(path):
    """sha -> identity row built from kind=extract (doc identity) and kind=read records that carry an identity block."""
    rows = {}
    def pg(sha, n, ident, row):
        if any(ident.values()):
            row["pages"].append({"page": n, **ident})
    for r in read_jsonl(path):
        k = r.get("kind")
        if k == "extract" and r.get("identity"):
            ids = r.get("page_ids") or []
            sha = (ids[0] if ids else r.get("doc_id", "")).rsplit("_", 1)[0]
            if not sha: continue
            ident = _ident(r["identity"])
            if not any(ident.values()): continue
            row = rows.setdefault(sha, {"sha256": sha, "src": r.get("src", ""), "pages": []})
            for i in ids or [sha + "_0"]:
                try: n = int(i.rsplit("_", 1)[1]) + 1
                except (ValueError, IndexError): n = 1
                if not any(p["page"] == n for p in row["pages"]): row["pages"].append({"page": n, **ident})
        elif k == "read" and isinstance(r.get("identity"), dict) and r.get("id") and "_" in r["id"]:
            sha, idx = r["id"].rsplit("_", 1)
            ident = _ident(r["identity"])
            if not any(ident.values()) or not idx.isdigit(): continue
            row = rows.setdefault(sha, {"sha256": sha, "src": "", "pages": []})
            n = int(idx) + 1
            if not any(p["page"] == n for p in row["pages"]): row["pages"].append({"page": n, **ident})
    for row in rows.values():
        row["pages"].sort(key=lambda p: p["page"])
        best = max(row["pages"], key=_score)
        row.update({k: best[k] for k in FIELDS})
        row["pages_read"] = len(row["pages"])
    return rows


def spent_usd(ctx):
    """Spend of the run so far, from the one ledger, excluding the resolver's own cost (the resolver keeps its own resumable cost.json)."""
    return sum(v for k, v in LG.sync(ctx).by_stage().items() if k != "resolve")


def resolver_env(ctx):
    """-> (env, cwd). cwd=resolver_path so its classifier package is not shadowed by ours; error if resolver unavailable."""
    env = dict(os.environ)
    if ctx.resolver_path:
        env["PYTHONPATH"] = os.path.abspath(ctx.resolver_path) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return env, os.path.abspath(ctx.resolver_path)
    try:
        import importlib.util
        ok = importlib.util.find_spec("classifier.resolver") is not None
    except Exception: ok = False
    if not ok:
        raise RuntimeError("classifier.resolver is not importable and ctx.resolver_path is not set: pass --resolver-path <dir with classifier/resolver>")
    return env, None


def run(ctx):
    info = {"files": 0, "from_reads": 0, "from_cache": 0, "from_extract": 0, "no_identity": [], "cost_usd": 0.0}
    files = read_jsonl(ctx.files_jsonl)
    manifest = {m.get("sha256"): m for m in read_jsonl(ctx.ingest_manifest)}
    shas = []
    for f in files:
        if f.get("sha256") and f["sha256"] not in shas: shas.append(f["sha256"])
    info["files"] = len(shas)
    existing = {r["sha256"]: r for r in read_jsonl(ctx.identity_jsonl) if r.get("sha256") and "error" not in r}
    out = dict(existing)
    reads = rows_from_reads(ctx.read_out)
    for sha, r in reads.items():
        if sha in shas and sha not in out:
            out[sha] = r; info["from_reads"] += 1
    if ctx.identity_cache:
        for r in read_jsonl(ctx.identity_cache):
            if r.get("sha256") in shas and r["sha256"] not in out and "error" not in r:
                out[r["sha256"]] = r; info["from_cache"] += 1
    todo = [s for s in shas if s not in out]
    if todo and ctx.max_usd > 0 and not ctx.resolver_offline:
        npages = {}
        for p in read_jsonl(ctx.pages_jsonl): npages[p["sha256"]] = npages.get(p["sha256"], 0) + 1
        led = LG.sync(ctx); budget = led.remaining()      # whole-run ledger, not the full --max-usd
        pick, est = [], 0.0
        for s in todo:
            c = max(npages.get(s, 5), 1) * GEMINI_USD_PER_PAGE
            if est + c > budget: break
            pick.append(s); est += c
        if pick:
            env, cwd = resolver_env(ctx)
            inp, outp = ctx.p("identity", "extract_in.jsonl"), ctx.p("identity", "extract_out.jsonl")
            srcs = {f["sha256"]: f.get("rel") or f.get("file", "") for f in files if f.get("sha256")}
            write_jsonl_atomic(inp, [{"sha256": s, "src": srcs.get(s, ""), "object": (manifest.get(s) or {}).get("object", "")} for s in pick])
            led.charge("identity", est, estimate=True, note=f"{len(pick)} files")      # reserve before the paid subprocess: a kill must not lose it
            with open(ctx.p("identity", "extract.log"), "a") as lg:
                cp = subprocess.run([sys.executable, "-m", "classifier.identity.extract", "--in", os.path.abspath(inp), "--out", os.path.abspath(outp)],
                                    env=env, cwd=cwd, stdout=lg, stderr=subprocess.STDOUT)
            info["extract_rc"] = cp.returncode
            for r in read_jsonl(outp):
                if r.get("sha256") in pick and "error" not in r:
                    out[r["sha256"]] = r; info["from_extract"] += 1
            info["cost_usd"] = round(est, 4)
            if cp.returncode != 0: ctx.log(f"identity: extract exited {cp.returncode}, see identity/extract.log")
    info["no_identity"] = [s for s in shas if s not in out]
    write_jsonl_atomic(ctx.identity_jsonl, [out[s] for s in out])
    info["rows"] = len(out)
    return info
