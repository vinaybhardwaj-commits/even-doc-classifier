import json, os, pytest
from classifier.readextract import pipeline, extract as ex, read as rd, schemas
from classifier.readextract.cost import CostMeter, Limiter, BudgetExceeded
from classifier.readextract.engines import Engine
from conftest import Fake, doc_json

TEXT = "Patient Asha Rao UHID EH123456 Hemoglobin 12.1"

def responder(cls_json=None, text=TEXT, flags='{"handwritten": false, "kannada": false}'):
    def f(system, images, user, n):
        if system == rd.TRANSCRIBE_PROMPT: return text
        if system == rd.FLAG_PROMPT: return flags
        cls = next((c for c in schemas.CLASS_FIELDS if schemas.system_prompt(c) == system), "OTHER")
        return (cls_json or {}).get(cls) or doc_json(cls)
    return f

def mk(env, resp=None, **over):
    meter, lim = env
    resp = resp or responder()
    engs = {n: Fake(n, lim, meter, over.get(n, resp)) for n in ("sonnet", "opus", "gflash")}
    return engs, meter, lim

def run(tmp_path, env, pages, labels, resp=None, out="o.jsonl", **kw):
    engs, meter, lim = mk(env, resp, **kw.pop("over", {}))
    o = str(tmp_path / out)
    r = pipeline.Runner(o, engs, meter, lim, loader=lambda p: p.encode(), **kw).run(pages, labels)
    return engs, r, pipeline.read_jsonl(o)

def pg(i, **k): return {"id": i, "path": f"/x/{i}.png", **k}

def used(engs): return {n: len(e.calls) for n, e in engs.items() if e.calls}

def test_routing_end_to_end(tmp_path, env):
    pages = [pg("p1", handwritten=False, kannada=False), pg("p2", handwritten=True, kannada=False), pg("p3", handwritten=False, kannada=True), pg("p4")]
    labels = {"p1": "PRESCRIPTION", "p2": "PRESCRIPTION", "p3": "DISCHARGE_SUMMARY", "p4": "CLINICAL_NOTES"}
    engs, r, recs = run(tmp_path, env, pages, labels, flags="none")
    reads = {x["id"]: x for x in recs if x["kind"] == "read"}
    assert {i: reads[i]["engine"] for i in reads} == {"p1": "sonnet", "p2": "opus", "p3": "opus", "p4": "sonnet"}
    assert reads["p4"]["route_reason"] == "unknown" and reads["p1"]["text"] == TEXT
    exts = {x["doc_id"]: x for x in recs if x["kind"] == "extract"}
    assert len(exts) == 4 and all(e["engine"] == "sonnet" and e["escalated"] is False for e in exts.values())
    assert engs["gflash"].calls == []      # flags none: no detector, no Flash

def test_flag_detector_used_only_when_flags_missing(tmp_path, env):
    pages = [pg("a", handwritten=False, kannada=False), pg("b")]
    engs, r, recs = run(tmp_path, env, pages, {"a": "PRESCRIPTION", "b": "PRESCRIPTION"}, resp=responder(flags='{"handwritten": true, "kannada": false}'))
    assert len([c for c in engs["gflash"].calls if c[0] == rd.FLAG_PROMPT]) == 1
    rd_ = {x["id"]: x for x in recs if x["kind"] == "read"}
    assert rd_["a"]["engine"] == "sonnet" and rd_["b"]["engine"] == "opus" and rd_["b"]["flags"]["source"] == "gemini_flash"

def test_detector_failure_means_sonnet(tmp_path, env):
    engs, r, recs = run(tmp_path, env, [pg("b")], {"b": "PRESCRIPTION"}, over={"gflash": lambda *a: "not json"})
    x = [x for x in recs if x["kind"] == "read"][0]
    assert x["engine"] == "sonnet" and x["flags"]["source"] == "detector_failed"

def test_handwritten_label_hint_skips_detector(tmp_path, env):
    engs, r, recs = run(tmp_path, env, [pg("b")], {"b": "HANDWRITTEN_NOTE_UNTITLED"})
    assert engs["gflash"].calls == [] or all(c[0] != rd.FLAG_PROMPT for c in engs["gflash"].calls)
    assert [x for x in recs if x["kind"] == "read"][0]["engine"] == "opus"

def test_lab_flash_primary_no_escalation(tmp_path, env):
    engs, r, recs = run(tmp_path, env, [pg("l", handwritten=False, kannada=False)], {"l": "LAB_HEMATOLOGY"})
    e = [x for x in recs if x["kind"] == "extract"][0]
    assert e["engine"] == "gflash" and not e["escalated"] and e["cls"] == "LAB_REPORT"
    assert [c["engine"] for c in e["calls"]] == ["gflash"] and e["identity"]["patient_name"]["engine"] == "gflash"
    assert engs["sonnet"].calls and all(c[0] == rd.TRANSCRIBE_PROMPT for c in engs["sonnet"].calls)  # sonnet only read

def test_lab_escalates_on_missing_required(tmp_path, env):
    resp = responder({"LAB_REPORT": doc_json("LAB_REPORT", tests=False)})
    flash = lambda s, i, u, n: doc_json("LAB_REPORT", tests=False)
    sonnet = lambda s, i, u, n: TEXT if s == rd.TRANSCRIBE_PROMPT else doc_json("LAB_REPORT")
    engs, r, recs = run(tmp_path, env, [pg("l", handwritten=False, kannada=False)], {"l": "LAB_REPORT"}, over={"gflash": flash, "sonnet": sonnet})
    e = [x for x in recs if x["kind"] == "extract"][0]
    assert e["escalated"] and e["engine"] == "sonnet" and "missing:fields.tests" in e["escalation_reasons"]
    assert [c["role"] for c in e["calls"]] == ["primary", "escalation"]
    assert e["fields"]["tests"]["engine"] == "sonnet" and e["identity"]["patient_name"]["confidence"] == 1.0   # both engines agree
    assert abs(e["cost_usd"] - sum(c["cost_usd"] for c in e["calls"])) < 1e-6

def test_lab_escalates_on_identity_disagreement_with_read(tmp_path, env):
    flash = lambda s, i, u, n: doc_json("LAB_REPORT", name="Zzyzx Qwerty", uhid="ZZ999999")
    sonnet = lambda s, i, u, n: TEXT if s == rd.TRANSCRIBE_PROMPT else doc_json("LAB_REPORT")
    engs, r, recs = run(tmp_path, env, [pg("l", handwritten=False, kannada=False)], {"l": "LAB_REPORT"}, over={"gflash": flash, "sonnet": sonnet})
    e = [x for x in recs if x["kind"] == "extract"][0]
    assert e["escalated"] and "identity_disagrees_with_read" in e["escalation_reasons"] and e["engine"] == "sonnet"

def test_identity_disagrees_unit():
    assert not ex.identity_disagrees({"uhid": "EH123456", "patient_name": "Asha Rao"}, TEXT)
    assert not ex.identity_disagrees({"uhid": "EH-123456", "patient_name": "ASHA RAO"}, TEXT)
    assert ex.identity_disagrees({"uhid": "EH999999", "patient_name": "Asha Rao"}, TEXT)
    assert not ex.identity_disagrees({"uhid": "X1", "patient_name": None}, "")   # no read text: no check

def test_lab_primary_failure_escalates(tmp_path, env):
    flash = lambda s, i, u, n: "garbage"
    engs, r, recs = run(tmp_path, env, [pg("l", handwritten=False, kannada=False)], {"l": "LAB_REPORT"}, over={"gflash": flash})
    e = [x for x in recs if x["kind"] == "extract"][0]
    assert e["engine"] == "sonnet" and "primary_failed" in e["escalation_reasons"] and e["calls"][0]["role"] == "primary_failed"
    assert e["cost_usd"] > 0 and e["calls"][0]["cost_usd"] > 0     # failed attempts are billed and counted

def test_failed_answers_are_not_results_and_are_retried_on_resume(tmp_path, env):
    pages, labels = [pg("p", handwritten=False, kannada=False)], {"p": "PRESCRIPTION"}
    bad = lambda s, i, u, n: TEXT if s == rd.TRANSCRIBE_PROMPT else "not json at all"
    engs, r, recs = run(tmp_path, env, pages, labels, over={"sonnet": bad})
    assert [x["kind"] for x in recs] == ["read", "error"] and r["errors"] == 1 and r["extracts"] == 0
    assert recs[1]["stage"] == "extract" and recs[1]["cost_usd"] > 0
    # resume with a working engine: read is not repeated, extract is done
    env2 = (CostMeter(), Limiter())
    engs2, r2, recs2 = run(tmp_path, env2, pages, labels)
    assert engs2["sonnet"].calls and all(c[0] != rd.TRANSCRIBE_PROMPT for c in engs2["sonnet"].calls)
    assert [x["kind"] for x in recs2].count("extract") == 1

def test_resume_makes_zero_calls_and_no_duplicates(tmp_path, env):
    pages = [pg(f"p{i}", handwritten=False, kannada=False) for i in range(5)] + [pg("l", handwritten=False, kannada=False)]
    labels = {**{f"p{i}": "PRESCRIPTION" for i in range(5)}, "l": "LAB_REPORT"}
    run(tmp_path, env, pages, labels)
    n1 = len(pipeline.read_jsonl(str(tmp_path / "o.jsonl")))
    engs, r, recs = run(tmp_path, (CostMeter(), Limiter()), pages, labels)
    assert used(engs) == {} and len(recs) == n1 == 12 and r["docs_todo"] == 0

def test_torn_last_line_is_redone(tmp_path, env):
    pages, labels = [pg("p", handwritten=False, kannada=False)], {"p": "OTHER"}
    run(tmp_path, env, pages, labels)
    o = tmp_path / "o.jsonl"; lines = o.read_text().splitlines()
    o.write_text(lines[0] + "\n" + lines[1][:20])      # crash mid-write of the extract record
    engs, r, recs = run(tmp_path, (CostMeter(), Limiter()), pages, labels)
    assert sum(x.get("kind") == "extract" for x in recs) == 1 and used(engs) == {"sonnet": 1}

def test_budget_cap_stops_and_resume_continues(tmp_path, env):
    meter, lim = CostMeter(max_usd=0.5), Limiter(1)
    pages = [pg(f"p{i}", handwritten=False, kannada=False) for i in range(20)]
    labels = {p["id"]: "ADMISSION_SLIP" for p in pages}
    engs = {n: Fake(n, lim, meter, responder(), tok=(10000, 2000)) for n in ("sonnet", "opus", "gflash")}   # 0.06 usd per call
    o = str(tmp_path / "o.jsonl")
    r = pipeline.Runner(o, engs, meter, lim, loader=lambda p: p.encode(), flags="none", workers=1).run(pages, labels)
    assert r["stopped_on_budget"] and meter.spent <= 0.5 + 1e-9 and meter.reserved == 0
    done = len(pipeline.read_jsonl(o)); assert 0 < done < 40
    assert pipeline.prior_spend(o) <= 0.5 + 1e-9
    # resumed run starts from prior spend, so the same cap leaves no room
    m2 = CostMeter(0.5, pipeline.prior_spend(o)); l2 = Limiter(1)
    e2 = {n: Fake(n, l2, m2, responder()) for n in ("sonnet", "opus", "gflash")}
    r2 = pipeline.Runner(o, e2, m2, l2, loader=lambda p: p.encode(), flags="none").run(pages, labels)
    assert r2["stopped_on_budget"] and sum(len(e.calls) for e in e2.values()) <= 1

def test_budget_reservation_blocks_inflight_overshoot():
    m = CostMeter(0.10)
    m.reserve(0.06)
    with pytest.raises(BudgetExceeded): m.reserve(0.06)
    m.settle(0.06, "sonnet", 0.01); m.reserve(0.06)

def test_concurrency_cap_shared_across_engines(tmp_path):
    meter, lim = CostMeter(), Limiter(3)
    engs = {n: Fake(n, lim, meter, responder(), delay=0.02) for n in ("sonnet", "opus", "gflash")}
    pages = [pg(f"p{i}", handwritten=i % 2 == 0, kannada=False) for i in range(40)]
    labels = {p["id"]: "PRESCRIPTION" for p in pages}
    r = pipeline.Runner(str(tmp_path / "o.jsonl"), engs, meter, lim, loader=lambda p: p.encode(), flags="none", workers=16).run(pages, labels)
    assert r["peak_concurrency"] <= 3 and r["peak_concurrency"] >= 2
    assert sum(len(e.calls) for e in engs.values()) == 80 and set(used(engs)) >= {"sonnet", "opus"}

def test_multipage_doc_uses_segmenter_and_reads_pages_together(tmp_path, env):
    pages = [pg("a1", file="F", page=1, handwritten=False, kannada=False), pg("a2", file="F", page=2, handwritten=False, kannada=False), pg("a3", file="F", page=3, handwritten=False, kannada=False)]
    labels = {"a1": "PRESCRIPTION", "a2": "PRESCRIPTION", "a3": "DISCHARGE_SUMMARY"}
    engs, r, recs = run(tmp_path, env, pages, labels)
    exts = {x["doc_id"]: x for x in recs if x["kind"] == "extract"}
    assert set(exts) == {"F#1-2", "F#3-3"} and exts["F#1-2"]["page_ids"] == ["a1", "a2"]
    assert any(c[1] == 2 for c in engs["sonnet"].calls)      # both pages in one extraction call
    assert {x["doc_id"] for x in recs if x["kind"] == "read"} == {"F#1-2", "F#3-3"}

def test_blank_and_photo_pages_skipped(tmp_path, env):
    engs, r, recs = run(tmp_path, env, [pg("b"), pg("c")], {"b": "BLANK", "c": "CLINICAL_PHOTO"}, flags="none")
    assert recs == [] and used(engs) == {}

def test_extract_is_on_images_not_text(tmp_path, env):
    engs, r, recs = run(tmp_path, env, [pg("p", handwritten=False, kannada=False)], {"p": "PRESCRIPTION"})
    sys_, n_img, user = [c for c in engs["sonnet"].calls if c[0] != rd.TRANSCRIBE_PROMPT][0]
    assert n_img == 1 and TEXT not in user and TEXT not in sys_

def test_docai_fallback_only_on_failure(tmp_path, env):
    meter, lim = env
    engs = {n: Fake(n, lim, meter, responder()) for n in ("sonnet", "opus", "gflash")}
    engs["sonnet"] = Fake("sonnet", lim, meter, lambda s, i, u, n: "" if s == rd.TRANSCRIBE_PROMPT else doc_json("PRESCRIPTION"))
    f = tmp_path / "pg.png"; f.write_bytes(b"png")
    class DocAI(Engine):
        name = "docai"
        def _call(self, system, images, user_text, max_tokens=None): return "docai text", 0, 0
    o = str(tmp_path / "o.jsonl")
    pipeline.Runner(o, engs, meter, lim, loader=lambda p: b"j", flags="none", docai=DocAI(lim, meter, sleep=lambda s: None)).run([{"id": "p", "path": str(f), "handwritten": False, "kannada": False}], {"p": "PRESCRIPTION"})
    x = [r for r in pipeline.read_jsonl(o) if r["kind"] == "read"][0]
    assert x["engine"] == "docai" and x["confidence"] <= 0.5 and x["route_reason"].startswith("fallback")
