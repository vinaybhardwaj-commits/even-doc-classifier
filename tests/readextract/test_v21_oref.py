"""Refuter (readextract-v21-oref) tests against v2.1. Synthetic data only, no network.
strict xfail = a confirmed defect: the test asserts the CORRECT behaviour and will XPASS (fail the suite) once fixed, so remove the marker then."""
import json, os
import pytest
from classifier.readextract import pipeline, pipeline21, batch as bt, read as rd
from classifier.readextract.cost import BudgetExceeded, CostMeter, Limiter
from test_v21 import mk, run, pg, mk_batch, good, answer, TEXT, cls_of_system
from conftest import Fake, doc_json


def ingest(b, runner, o):
    runner.f = open(o, "a")
    try:
        return b.ingest(runner, runner.write)
    finally:
        runner.f.close()


# ---- batch: shards below MIN_RECORDS are dropped for good ---------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="MAJOR: 'too_small_run_realtime' shards are never run by anything; their pages get no transcription")
def test_small_shard_pages_still_get_transcribed(tmp_path, env):
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, n=2)    # 1 opus + 1 sonnet record: both below MIN_RECORDS=100
    b.prepare(deferred); b.submit("bkt", "role"); b.poll()
    ingest(b, runner, o)
    reads = {r["id"] for r in pipeline.read_jsonl(o) if r["kind"] == "read"}
    assert reads == {"p0", "p1"}


# ---- batch: spend is not capped -------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="MAJOR: batch prepare/submit never consult the cost cap; --max-usd only covers flag/cheap calls")
def test_batch_submit_respects_cost_cap(tmp_path, env, monkeypatch):
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, n=3)
    meter.max_usd = meter.spent + 0.001          # cap far below 3 pages of Opus/Sonnet output
    b.prepare(deferred)
    try:
        b.submit("bkt", "role")
    except BudgetExceeded:
        pass
    assert b.bedrock.jobs == {}


# ---- batch ingest: budget stop during a real-time redo loses the 'written' state -> duplicates on rerun ------------
@pytest.mark.xfail(strict=True, reason="MAJOR: BudgetExceeded in ingest's redo escapes before save(); rerun re-writes docs already written")
def test_ingest_budget_stop_does_not_duplicate_records(tmp_path, env, monkeypatch):
    for k in pipeline21.COMBINE:
        monkeypatch.setitem(pipeline21.COMBINE, k, True)
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)

    def answerer(rec):
        if int(rec["recordId"][1:]) == 2:     # last record errors -> real-time redo
            return {"recordId": rec["recordId"], "modelInput": {}, "error": {"errorCode": 500, "errorMessage": "x"}}
        return good()(rec)
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, n=3, answerer=answerer)
    b.prepare(deferred); b.submit("bkt", "role"); b.poll()
    meter.max_usd = meter.spent            # no room for the redo
    try:
        ingest(b, runner, o)
    except BudgetExceeded:
        pass
    meter.max_usd = None
    b2 = bt.Batch(b.work, b.loader, s3=s3, bedrock=b.bedrock)     # restart, as the CLI would
    ingest(b2, runner, o)
    ids = [r["id"] for r in pipeline.read_jsonl(o) if r["kind"] == "read"]
    assert sorted(ids) == sorted(set(ids)), f"duplicate read records: {ids}"


# ---- batch ingest: a failed redo loses its spend from the ledger ---------------------------------------------------
@pytest.mark.xfail(strict=True, reason="MINOR: ingest has no spend_adjust; batch cost + failed redo cost of an unusable record never reaches the ledger")
def test_ingest_failed_redo_spend_reaches_ledger(tmp_path, env, monkeypatch):
    for k in pipeline21.COMBINE:
        monkeypatch.setitem(pipeline21.COMBINE, k, True)
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)

    def answerer(rec):     # a billed but cut-off answer
        return {"recordId": rec["recordId"], "modelOutput": {"content": [{"type": "text", "text": "<transcription>cut"}], "stop_reason": "max_tokens",
                                                             "usage": {"input_tokens": 2000, "output_tokens": 8000}}}
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, n=1, answerer=answerer)
    b.prepare(deferred); b.submit("bkt", "role"); b.poll()
    for e in engs.values():
        e.responder = lambda *a: RuntimeError("down")
    before = pipeline.prior_spend(o)
    st = ingest(b, runner, o)
    assert st["errors"] == 1
    assert pipeline.prior_spend(o) - before >= bt.batch_cost("opus", 2000, 8000) - 1e-9


# ---- real time: a failure on page 2 throws away page 1's finished (paid) transcription -----------------------------
@pytest.mark.xfail(strict=True, reason="MAJOR: v2 wrote each read as it finished; v2.1 drops the whole document's reads on one page failure (lost + re-billed on resume)")
def test_page_failure_keeps_other_pages_reads(tmp_path, env):
    pages = [pg("p1", doc_id="d", handwritten=False, kannada=False), pg("p2", doc_id="d", handwritten=False, kannada=False)]
    engs, meter, lim = mk(env)
    base = engs["sonnet"].responder

    def fail_p2(system, images, user, n):
        return RuntimeError("down") if images[0] == b"/x/p2.png" else base(system, images, user, n)
    for e in engs.values():
        e.responder = fail_p2
    o = str(tmp_path / "o.jsonl")
    pipeline21.Runner21(o, engs, meter, lim, loader=lambda p: p.encode(), flags="none").run(pages, {"p1": "LAB_REPORT", "p2": "LAB_REPORT"})
    recs = pipeline.read_jsonl(o)
    assert "p1" in {r["id"] for r in recs if r["kind"] == "read"}


def test_page_failure_spend_still_on_ledger(tmp_path, env):
    """Ledger holds: whatever is dropped, spend_adjust carries it (positive control for the test above)."""
    pages = [pg("p1", doc_id="d", handwritten=False, kannada=False), pg("p2", doc_id="d", handwritten=False, kannada=False)]
    engs, meter, lim = mk(env)
    base = engs["sonnet"].responder
    for e in engs.values():
        e.responder = lambda s, im, u, n, base=base: RuntimeError("down") if im[0] == b"/x/p2.png" else base(s, im, u, n)
    o = str(tmp_path / "o.jsonl")
    pipeline21.Runner21(o, engs, meter, lim, loader=lambda p: p.encode(), flags="none").run(pages, {"p1": "LAB_REPORT", "p2": "LAB_REPORT"})
    assert pipeline.prior_spend(o) == pytest.approx(meter.spent, abs=1e-5)


# ---- cost cap: real-time combined path stops at the cap and the ledger carries the spend --------------------------
def test_cap_stops_combined_run_and_resume_sees_spend(tmp_path, env):
    meter, lim = CostMeter(max_usd=0.5), Limiter(4)
    pages = [pg(f"p{i}", doc_id=f"d{i}", handwritten=False, kannada=False) for i in range(40)]
    engs, _, _ = mk((meter, lim))
    o = str(tmp_path / "o.jsonl")
    res = pipeline21.Runner21(o, engs, meter, lim, loader=lambda p: p.encode(), flags="none").run(pages, {p["id"]: "LAB_REPORT" for p in pages})
    assert res["stopped_on_budget"] and meter.spent <= 0.5
    assert pipeline.prior_spend(o) == pytest.approx(meter.spent, abs=1e-5)
    m2 = CostMeter(0.5, pipeline.prior_spend(o))
    engs2, _, _ = mk((m2, lim))
    res2 = pipeline21.Runner21(o, engs2, m2, lim, loader=lambda p: p.encode(), flags="none").run(pages, {p["id"]: "LAB_REPORT" for p in pages})
    assert res2["stopped_on_budget"] and m2.spent <= 0.5


def test_combined_worst_case_reservation_uses_12000_tokens(tmp_path, env):
    engs, res, recs = run(tmp_path, env, [pg("p", handwritten=False, kannada=False)], {"p": "LAB_REPORT"}, flags="none")
    assert engs["sonnet"].max_tokens_seen == [12000]


# ---- routing: unknown flags go to the combined call ------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="MINOR: detector failure leaves handwritten unknown -> treated as 'printed' -> combined call, not the v2 two calls")
def test_unknown_flags_keep_two_call_path(tmp_path, env):
    engs, res, recs = run(tmp_path, env, [pg("u")], {"u": "DISCHARGE_SUMMARY"}, flags="none")
    r = next(x for x in recs if x["kind"] == "read")
    assert r["route_reason"].startswith("split")


# ---- schema: extract-record engine for split handwritten pages -------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="MINOR: v2 extract engine was the extractor (sonnet); v2.1 split pages report the READ engine (opus) on extract and field records")
def test_split_handwritten_extract_engine_is_the_extractor(tmp_path, env):
    engs, res, recs = run(tmp_path, env, [pg("h", handwritten=True, kannada=False)], {"h": "DISCHARGE_SUMMARY"}, flags="none")
    e = next(x for x in recs if x["kind"] == "extract")
    assert e["engine"] == "sonnet"


# ---- routing: what the brief requires --------------------------------------------------------------------------------
@pytest.mark.parametrize("hw,kn,eng", [(True, False, "opus"), (False, True, "opus"), (True, True, "opus")])
def test_handwritten_and_kannada_never_use_combined_prompt(tmp_path, env, hw, kn, eng):
    engs, res, recs = run(tmp_path, env, [pg("h", handwritten=hw, kannada=kn)], {"h": "LAB_REPORT"}, flags="none")
    sys_all = [c[0] for e in engs.values() for c in e.calls]
    assert not any(cls_of_system(s) for s in sys_all) and engs[eng].calls[0][0] == rd.TRANSCRIBE_PROMPT


def test_cheap_is_off_by_default():
    from classifier.readextract.__main__ import main
    import argparse
    with pytest.raises(SystemExit):
        main(["run", "--help"])
    r = pipeline21.Runner21("/dev/null", {"gflash": object()}, CostMeter(), Limiter(1))
    assert r.cheap is False
