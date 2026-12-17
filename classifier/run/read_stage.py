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


def medgemma_read(ctx, rt, pages, todo, cls_of, label_of, docs, doc_of, taken, done_reads, mreader=None, opus=None):
    """MedGemma reader first pass over every readable page not read yet, Opus (image only) on the UNSURE ones (<= max_fallback_share of the run's pages). Adds the pages that have text to `taken`
    (slot medgemma_r); pages without any text stay pending. -> (summary, {page_id: pending reason})."""
    from . import mreader as M
    cfg = rt.read_cfg(); thr = M.ReadThresholds.load(rt.read_files(), cfg["adapter"]); paths = {p["id"]: p["path"] for p in pages if p.get("path")}
    ids = [i for i in todo if i in paths and i not in taken and i not in done_reads]; img = {i: paths[i] for i in ids}; hints = {p["id"]: p.get("page_type") for p in pages}
    if mreader is None:
        mreader = M.ModalReader(cfg["key"], gpu=cfg.get("gpu", "A100"), app=cfg.get("app", "mrd-medgemma"), batch=cfg.get("batch", 16), concurrency=cfg.get("concurrency", 4), timeout_s=cfg.get("timeout_s", 1200),
                                max_tokens=cfg.get("max_tokens", 5000), log=ctx.log)
    rows = M.read_cascade(img, mreader, thr, forms={i: label_of[i] for i in ids}, hints=hints, cache_path=ctx.p("read", "mreader.jsonl"), log=ctx.log); gate = None
    if opus is None and getattr(ctx, "opus_available", True) is False:
        from .opus_check import UnavailableOpus; opus = UnavailableOpus()      # startup check failed (no Bedrock access yet): UNSURE pages keep MedGemma's text, flagged read_lowconf
    if opus is None:
        before = None
        if ctx.max_usd and ctx.max_usd > 0:
            led = LG.sync(ctx); gate = LG.Gate(led, "read.opus"); before = lambda: gate.take(LG.EST["opus_call"])
        else: before = lambda: (_ for _ in ()).throw(RuntimeError("paid model call attempted with --max-usd 0"))      # no budget: UNSURE pages keep MedGemma's text, flagged read_lowconf
        opus = M.OpusRead(before_call=before)
    rows = M.apply_opus(rows, img, opus, float(cfg.get("max_fallback_share", 0.05)), cache_path=ctx.p("read", "opus_read.jsonl"))
    out, pend = {}, {}
    for i, r in rows.items():
        if not (r["text"] or "").strip(): pend[i] = "medgemma_" + (r["read_fallback_reason"] or "unread").split(">")[0]; continue
        meta = {k: r[k] for k in ("read_backend", "medgemma_conf", "read_fallback_reason", "decided_by", "page_type") if k in r}
        if r.get("read_lowconf"): meta["read_lowconf"] = True
        has_f = r.get("fields") is not None
        out[i] = {"page_id": i, "engine": "opus" if r["read_backend"] == "opus" else f"medgemma:{cfg['adapter']}", "transcription": r["text"], "fields": r.get("fields"), "identity": None, "no_fields": not has_f, "meta": meta,
                  "cost_usd": r["opus_usd"], "out_tok": r.get("out_tok") or 0}
    c = readers.ingest("medgemma_r", out, pages, cls_of, label_of, docs, doc_of, taken)
    s = M.summarize(rows, mreader, thr); s.update(adapter=cfg["adapter"], key=cfg["key"], thresholds=os.path.basename(rt.read_files()), routing_version=rt.version, routing_digest=rt.digest, ingest=c,
                                                  opus_usd_est=round(gate.used, 4) if gate else None)
    return s, pend


def run(ctx, runner_factory=None, mreader=None, opus=None):
    pages = read_jsonl(ctx.pages_jsonl)
    cls_of, label_of, docs, doc_of = readers.classify_pages(pages)
    todo = [p["id"] for p in pages if readers.readable(cls_of[p["id"]])]
    done_reads, done_docs, _ = _scan(ctx.read_out)
    summary = {"readers": {}, "pages_total": len(pages), "pages_not_readable": len(pages) - len(todo)}
    taken = {}
    wanted = list(ctx.readers or []); rt = getattr(ctx, "routing", None); mr = rt is not None and rt.read_primary(); pend_why = {}
    if mr:
        wanted = [w for w in wanted if w != "bedrock"]      # the bedrock reader runs Sonnet: never next to the MedGemma reader
        summary["medgemma_reader"], pend_why = medgemma_read(ctx, rt, pages, todo, cls_of, label_of, docs, doc_of, taken, done_reads, mreader, opus)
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
    if mr and "bedrock" in (ctx.readers or []): summary["readers"]["bedrock"] = {"status": "refused (MedGemma reader routing: no Sonnet)"}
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
    pend = [{"id": i, "reason": pend_why.get(i, reason)} for i in todo if i not in final_reads]
    write_jsonl_atomic(ctx.read_pending, pend)
    by_eng = {}
    for r in final_reads.values():
        by_eng[r.get("engine")] = by_eng.get(r.get("engine"), 0) + 1
    by_reader = {}
    for r in final_reads.values():
        k = (r.get("route_reason") or "").split("external:")[1] if str(r.get("route_reason")).startswith("external:") else "bedrock"
        by_reader[k] = by_reader.get(k, 0) + 1
    if mr: summary["medgemma_reader"]["pages_in_output"] = {k: sum(1 for r in final_reads.values() if r.get("read_backend") == k) for k in ("medgemma_r", "opus", "medgemma_r_lowconf")}
    summary.update(pages_readable=len(todo), pages_covered=len(todo) - len(pend), pages_pending=len(pend), docs_extracted=len(final_docs),
                   pages_by_reader=by_reader, engines=by_eng, cost_usd=round(spent, 6), max_usd=ctx.max_usd)
    os.makedirs(os.path.dirname(os.path.abspath(ctx.read_summary)), exist_ok=True)
    with open(ctx.read_summary + ".tmp", "w") as f:
        json.dump(summary, f, indent=1)
    os.replace(ctx.read_summary + ".tmp", ctx.read_summary)
    return summary
