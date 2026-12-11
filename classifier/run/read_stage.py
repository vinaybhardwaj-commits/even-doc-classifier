"""Read stage: cover every readable page by the first reader that has it (max-lanes, modal-ft, then bedrock if named and funded).
Writes ctx.read_out (append-only readextract schema), ctx.read_pending (rewritten atomically) and ctx.read_summary."""
import json, os
from classifier.readextract import pipeline
from . import readers, ledger as LG
from .config import read_jsonl, write_jsonl_atomic


def default_runner_factory(ctx, meter, limiter):
    """Real Bedrock runner, built exactly as classifier.readextract.__main__ does (imports are lazy so tests never load boto3)."""
    from classifier.readextract import pipeline21
    from classifier.readextract.engines import Bedrock, Gemini
    kw = dict(limiter=limiter, meter=meter)
    engines = {"sonnet": Bedrock("sonnet", profile="page-classifier", region="ap-south-1", **kw), "opus": Bedrock("opus", profile="page-classifier", region="ap-south-1", **kw),
               "gflash": Gemini(**kw)}
    return pipeline21.Runner21(ctx.read_out, engines, meter, limiter, flags="auto", cheap=False)


def _scan(path):
    reads, docs, spent = {}, set(), 0.0
    for r in pipeline.read_jsonl(path):
        spent += r.get("cost_usd", 0) or 0
        if r.get("kind") == "read":
            reads[r["id"]] = r
        elif r.get("kind") == "extract":
            docs.add(r["doc_id"])
    return reads, docs, spent


def _append(path, recs):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    torn = False
    if os.path.exists(path) and os.path.getsize(path) > 0:
        with open(path, "rb") as g:
            g.seek(-1, 2)
            torn = g.read(1) != b"\n"
    with open(path, "a", encoding="utf-8") as f:
        if torn:
            f.write("\n")
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def run(ctx, runner_factory=None):
    pages = read_jsonl(ctx.pages_jsonl)
    cls_of, label_of, docs, doc_of = readers.classify_pages(pages)
    todo = [p["id"] for p in pages if readers.readable(cls_of[p["id"]])]
    done_reads, done_docs, _ = _scan(ctx.read_out)
    summary = {"readers": {}, "pages_total": len(pages), "pages_not_readable": len(pages) - len(todo)}
    taken = {}
    wanted = list(ctx.readers or [])
    for slot in [s for s in wanted if s in ("max-lanes", "modal-ft")]:
        pat = ctx.max_lanes_glob if slot == "max-lanes" else ctx.modal_ft_glob
        if not pat:
            summary["readers"][slot] = {"status": "not configured"}
            continue
        rows, nfiles, bad = readers.load_rows(pat)
        c = readers.ingest(slot, rows, pages, cls_of, label_of, docs, doc_of, taken)
        summary["readers"][slot] = {"status": "ok", "files": nfiles, "malformed_rows": bad, **c}
    reads, exts = readers.records(taken, docs, cls_of, done_reads, done_docs)
    _append(ctx.read_out, reads + exts)
    summary["written"] = {"reads": len(reads), "extracts": len(exts)}
    covered = set(done_reads) | set(taken)
    reason = "no_reader"
    if "bedrock" in wanted:
        rest = [i for i in todo if i not in covered]
        if ctx.max_usd and ctx.max_usd > 0:
            if rest:
                from classifier.readextract.cost import CostMeter, Limiter
                led = LG.sync(ctx)      # whole-run ledger: the reader's cap is what the run has left, not the full --max-usd
                meter, lim = CostMeter(led.cap, led.spent()), Limiter(24)
                runner = (runner_factory or default_runner_factory)(ctx, meter, lim)
                files = {next(p for p in pages if p["id"] == i).get("sha256") for i in rest}
                sub = [{**p, "file": p.get("sha256")} for p in pages if p.get("sha256") in files]
                res = runner.run(sub, {p["id"]: p.get("form_code") for p in sub})
                summary["readers"]["bedrock"] = {"status": "ok", "pages_requested": len(rest), "result": res}
                LG.sync(ctx, led)       # charge what the readers wrote to reads.jsonl
                reason = "bedrock_incomplete"
            else:
                summary["readers"]["bedrock"] = {"status": "ok", "pages_requested": 0}
        else:
            summary["readers"]["bedrock"] = {"status": "disabled (max_usd is 0)"}
            reason = "bedrock_disabled"
    final_reads, final_docs, spent = _scan(ctx.read_out)
    pend = [{"id": i, "reason": reason} for i in todo if i not in final_reads]
    write_jsonl_atomic(ctx.read_pending, pend)
    by_eng = {}
    for r in final_reads.values():
        by_eng[r.get("engine")] = by_eng.get(r.get("engine"), 0) + 1
    by_reader = {}
    for r in final_reads.values():
        k = (r.get("route_reason") or "").split("external:")[1] if str(r.get("route_reason")).startswith("external:") else "bedrock"
        by_reader[k] = by_reader.get(k, 0) + 1
    summary.update(pages_readable=len(todo), pages_covered=len(todo) - len(pend), pages_pending=len(pend), docs_extracted=len(final_docs),
                   pages_by_reader=by_reader, engines=by_eng, cost_usd=round(spent, 6), max_usd=ctx.max_usd)
    os.makedirs(os.path.dirname(os.path.abspath(ctx.read_summary)), exist_ok=True)
    with open(ctx.read_summary + ".tmp", "w") as f:
        json.dump(summary, f, indent=1)
    os.replace(ctx.read_summary + ".tmp", ctx.read_summary)
    return summary
