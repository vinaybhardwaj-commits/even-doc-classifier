import argparse, os, sys, time
from . import common as C, stages as S


def run(batch_dir, manifest=None, stages=None, backends=None, regions=("asia-south1", "asia-southeast1"), concurrency=32, min_mem_gb=4.0,
        title_workers=16, key_n=200, router=None, guard=None, log=print, sleep=time.sleep, bucket="clinical-infra-mrd-drive-mirror", hospital=None):
    stages = stages or C.DEFAULT_STAGES
    bad = [s for s in stages if s not in C.STAGES]
    if bad: raise SystemExit(f"unknown stage(s): {bad}; choose from {C.STAGES}")
    stages = [s for s in C.STAGES if s in stages]            # always in pipeline order
    if "fetch" in stages and not manifest: raise SystemExit("--manifest is required for the fetch stage")
    os.makedirs(batch_dir, exist_ok=True); P = C.Paths(batch_dir, hospital)
    if backends is None:
        from .backends import RealBackends; backends = RealBackends(bucket=bucket)
    guard = guard or C.MemGuard(min_mem_gb)
    if hasattr(backends, "check_session") and any(s in stages for s in ("panel", "escalate", "key")): backends.check_session()   # refuse the wrong AWS session before any spend
    info = {}; kw = dict(log=log, guard=guard, sleep=sleep)
    for s in stages:
        t0 = time.time(); log(f"== {s}")
        if s == "fetch": info[s] = S.fetch(P, manifest, backends, log=log)
        elif s == "route": info[s] = S.route(P, router=router, log=log)
        elif s == "titles": info[s] = S.titles(P, backends, regions=regions, workers_per_region=title_workers, **kw)
        elif s == "tier": info[s] = S.tier(P, log=log)
        elif s == "panel": info[s] = S.panel(P, backends, concurrency=concurrency, **kw)
        elif s == "escalate": info[s] = S.escalate(P, backends, concurrency=concurrency, **kw)
        elif s == "assemble": info[s] = S.assemble(P, log=log, stage_info=info)
        elif s == "novelty": info[s] = S.novelty(P, backends, log=log)
        elif s == "key": info[s] = S.key(P, backends, n=key_n, concurrency=concurrency, **kw)
        log(f"== {s} done in {time.time() - t0:.0f}s")
    return info


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m classifier.pipeline", description="Resumable batch page classifier. Re-run the same command to resume.")
    sub = ap.add_subparsers(dest="cmd", required=True); r = sub.add_parser("run")
    r.add_argument("--batch-dir", required=True); r.add_argument("--manifest", help="mirror manifest JSONL (rows: status, sha256, object, kind)")
    r.add_argument("--stages", help=f"comma list from {','.join(C.STAGES)} (default: all but key)")
    r.add_argument("--bucket", default="clinical-infra-mrd-drive-mirror")
    r.add_argument("--regions", default="asia-south1,asia-southeast1", help="Vertex regions for the title reader; pages are split by hash")
    r.add_argument("--concurrency", type=int, default=32, help="GLOBAL in-flight model calls across all panel models")
    r.add_argument("--title-workers", type=int, default=16, help="in-flight title calls per region")
    r.add_argument("--min-mem-gb", type=float, default=4.0, help="pause new work while MemAvailable is below this")
    r.add_argument("--key-n", type=int, default=200)
    a = ap.parse_args(argv)
    run(a.batch_dir, a.manifest, a.stages.split(",") if a.stages else None, regions=tuple(a.regions.split(",")), concurrency=a.concurrency,
        min_mem_gb=a.min_mem_gb, title_workers=a.title_workers, key_n=a.key_n, bucket=a.bucket)
