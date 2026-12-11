"""v2.1: combined one-call schema, QC gate, cheap-first fallback, batch record build / ingest round trip. Synthetic data only, no network."""
import io, json, os
import pytest
from classifier.readextract import pipeline, pipeline21, combined, qc, schemas, batch as bt, read as rd
from classifier.readextract.cost import CostMeter, Limiter
from classifier.readextract.engines import CallFailed
from conftest import Fake, doc_json

TEXT = "Patient Asha Rao UHID EH123456 Hemoglobin 12.1 g/dL"


def answer(cls="LAB_REPORT", text=TEXT, **kw):
    return f"<transcription>\n{text}\n</transcription>\n<fields>{doc_json(cls, **kw)}</fields>"


def cls_of_system(system):
    return next((c for c in list(schemas.CLASS_FIELDS) + ["OTHER"] if combined.system_prompt(c) == system), None)


def responder(text=TEXT, flags='{"handwritten": false, "kannada": false}', per_cls=None):
    def f(system, images, user, n):
        if system == rd.FLAG_PROMPT:
            return flags
        if system == rd.TRANSCRIBE_PROMPT:
            return text
        c = cls_of_system(system)
        return (per_cls or {}).get(c) or answer(c, text)
    return f


def mk(env, resp=None, **over):
    meter, lim = env
    resp = resp or responder()
    return {n: Fake(n, lim, meter, over.get(n, resp)) for n in ("sonnet", "opus", "gflash")}, meter, lim


def run(tmp_path, env, pages, labels, resp=None, over=None, cheap=False, **kw):
    engs, meter, lim = mk(env, resp, **(over or {}))
    o = str(tmp_path / "o.jsonl")
    res = pipeline21.Runner21(o, engs, meter, lim, loader=lambda p: p.encode(), cheap=cheap, **kw).run(pages, labels)
    return engs, res, pipeline.read_jsonl(o)


def pg(i, **k):
    return {"id": i, "path": f"/x/{i}.png", **k}


# ---- combined schema -----------------------------------------------------------------------------------------------
def test_system_prompt_is_constant_per_class_and_carries_both_tasks():
    for c in schemas.CLASS_FIELDS:
        s = combined.system_prompt(c)
        assert s == combined.system_prompt(c) and "<transcription>" in s and "<fields>" in s and schemas.shape(c) in s
        assert "Output only the transcription" not in s
    assert combined.system_prompt("LAB_REPORT") != combined.system_prompt("DISCHARGE_SUMMARY")


def test_parse_combined_roundtrip_and_cut_off():
    t, obj = combined.parse_combined(answer("DISCHARGE_SUMMARY", "line1 | a\nline2 | b"))
    assert t == "line1 | a\nline2 | b" and set(obj) == {"identity", "fields"}
    n = schemas.normalize("DISCHARGE_SUMMARY", obj)
    assert set(n) == {"identity", "fields"} and set(n["fields"]) == set(schemas.CLASS_FIELDS["DISCHARGE_SUMMARY"])
    assert combined.parse_combined("<transcription>abc</transcription><fields>{\"identity\": {") is None      # cut off
    assert combined.parse_combined("just a transcription") is None


def test_one_call_per_page_and_v2_record_schema(tmp_path, env):
    pages = [pg("p1", doc_id="d1", handwritten=False, kannada=False), pg("p2", doc_id="d1", handwritten=False, kannada=False)]
    engs, res, recs = run(tmp_path, env, pages, {"p1": "LAB_REPORT", "p2": "LAB_REPORT"}, flags="none")
    assert len(engs["sonnet"].calls) == 2 and engs["opus"].calls == [] and engs["gflash"].calls == []
    reads = [r for r in recs if r["kind"] == "read"]
    exts = [r for r in recs if r["kind"] == "extract"]
    assert len(reads) == 2 and len(exts) == 1
    assert set(reads[0]) == {"kind", "id", "doc_id", "label", "cls", "engine", "route_reason", "flags", "text", "confidence", "cost_usd", "in_tok", "out_tok", "latency_s"}
    assert set(exts[0]) == {"kind", "doc_id", "cls", "page_ids", "engine", "escalated", "escalation_reasons", "calls", "cost_usd", "confidence", "identity", "fields"}
    assert reads[0]["text"] == TEXT and exts[0]["identity"]["patient_name"]["value"] == "Asha Rao" and exts[0]["fields"]["tests"]["value"]
    assert exts[0]["cost_usd"] == 0.0 and sum(r["cost_usd"] for r in reads) > 0      # cost lives on the read records: never counted twice


def test_routing_handwritten_kannada_opus_else_sonnet(tmp_path, env):
    pages = [pg("a", handwritten=False, kannada=False), pg("b", handwritten=True, kannada=False), pg("c", handwritten=False, kannada=True), pg("d")]
    engs, res, recs = run(tmp_path, env, pages, {i: "DISCHARGE_SUMMARY" for i in "abcd"}, flags="none")
    eng = {r["id"]: r["engine"] for r in recs if r["kind"] == "read"}
    assert eng == {"a": "sonnet", "b": "opus", "c": "opus", "d": "sonnet"}


def test_no_extract_class_is_transcription_only(tmp_path, env):
    engs, res, recs = run(tmp_path, env, [pg("x", handwritten=False, kannada=False)], {"x": "BANK_DOCUMENT"}, flags="none")
    assert [r["kind"] for r in recs] == ["read"] and engs["sonnet"].calls[0][0] == rd.TRANSCRIBE_PROMPT


def test_truncated_combined_falls_back_to_two_call_path_nothing_dropped(tmp_path, env):
    def f(system, images, user, n):
        if cls_of_system(system):
            return ("<transcription>cut", "truncated")
        if system == rd.TRANSCRIBE_PROMPT:
            return TEXT
        return doc_json("LAB_REPORT")      # v2 extract prompt
    engs, res, recs = run(tmp_path, env, [pg("p", handwritten=False, kannada=False)], {"p": "LAB_REPORT"}, resp=f, flags="none")
    r = next(x for x in recs if x["kind"] == "read")
    e = next(x for x in recs if x["kind"] == "extract")
    assert r["text"] == TEXT and r["route_reason"].startswith("legacy") and e["identity"]["patient_name"]["value"] == "Asha Rao"
    assert res["legacy_pages"] == 1


# ---- QC gate -------------------------------------------------------------------------------------------------------
def norm_with(tests, **ident):
    n = schemas.normalize("LAB_REPORT", json.loads(doc_json("LAB_REPORT", **ident)))
    n["fields"]["tests"] = tests
    return n


def test_qc_length_against_ink_density():
    assert qc.length_reason("x" * 100, 1000) == "len_low"
    assert qc.length_reason("x" * 4000, 1000) == "len_high"
    assert qc.length_reason("x" * 1000, 1000) is None
    assert qc.length_reason("", 10) is None        # near-blank page: density says nothing


def test_qc_repetition_loop():
    assert qc.repetition_reason("\n".join(["Hemoglobin 12.1 g/dL normal range"] * 20)) == "repetition"
    assert qc.repetition_reason("\n".join(f"row number {i} value {i * 7}" for i in range(20))) is None


def test_qc_numbers_and_units():
    ok = norm_with([{"param_name": "Hb", "param_value": "12.1", "unit": "g/dL"}, {"param_name": "HIV", "param_value": "Non Reactive", "unit": None}])
    assert qc.numbers_reasons(ok, "Hb 12.1 g/dL HIV Non Reactive") == []
    bad = norm_with([{"param_name": "Hb", "param_value": "twelve-ish", "unit": "g/dL"}] * 3)
    assert "numbers_unparsed" in qc.numbers_reasons(bad, "Hb twelve-ish")
    invented = norm_with([{"param_name": "Hb", "param_value": "13.9", "unit": "g/dL"}])
    assert "numbers_not_in_transcription" in qc.numbers_reasons(invented, "Hb 12.1 g/dL")
    weird = norm_with([{"param_name": "Hb", "param_value": "12", "unit": "<<>>"}])
    assert "units_unparsed" in qc.numbers_reasons(weird, "Hb 12")


def test_qc_identity_must_agree_with_page_text():
    n = norm_with([], name="Asha Rao", uhid="EH123456")
    assert "identity_disagrees" not in qc.page_reasons("LAB_REPORT", b"", TEXT, n)
    assert "identity_disagrees" in qc.page_reasons("LAB_REPORT", b"", "Some other patient UHID ZZ999999", n)
    assert qc.page_reasons("LAB_REPORT", b"", "  ", n) == ["empty"]


def test_qc_doc_required_fields():
    n = norm_with([], name=None)
    assert "missing:identity.patient_name" in qc.doc_reasons("LAB_REPORT", n) and "missing:fields.tests" in qc.doc_reasons("LAB_REPORT", n)
    assert qc.doc_reasons("LAB_REPORT", norm_with([{"param_name": "Hb", "param_value": "1", "unit": None}])) == []


# ---- cheap first reader + fallback ------------------------------------------------------------------------------------
def test_cheap_accepted_costs_no_sonnet(tmp_path, env):
    engs, res, recs = run(tmp_path, env, [pg("p", handwritten=False, kannada=False)], {"p": "LAB_REPORT"}, cheap=True, flags="none")
    assert engs["sonnet"].calls == [] and len(engs["gflash"].calls) == 1
    r = next(x for x in recs if x["kind"] == "read")
    assert r["engine"] == "gflash" and r["route_reason"] == "cheap_first"
    assert res["cheap_accepted"] == 1 and res["cheap_fallback"] == 0


def test_cheap_failing_qc_falls_back_to_sonnet(tmp_path, env):
    # Flash invents a different identity than the page text it transcribed -> identity_disagrees -> Sonnet
    flash = lambda s, i, u, n: answer("LAB_REPORT", "Totally different page text UHID QQ000000", name="Asha Rao", uhid="EH123456")
    engs, res, recs = run(tmp_path, env, [pg("p", handwritten=False, kannada=False)], {"p": "LAB_REPORT"}, cheap=True, flags="none", over={"gflash": flash})
    assert len(engs["gflash"].calls) == 1 and len(engs["sonnet"].calls) == 1
    r = next(x for x in recs if x["kind"] == "read")
    e = next(x for x in recs if x["kind"] == "extract")
    assert r["engine"] == "sonnet" and e["escalated"] and "cheap:identity_disagrees" in e["escalation_reasons"]
    assert r["cost_usd"] > 0 and res["cheap_fallback"] == 1


def test_cheap_call_failure_falls_back(tmp_path, env):
    engs, res, recs = run(tmp_path, env, [pg("p", handwritten=False, kannada=False)], {"p": "LAB_REPORT"}, cheap=True, flags="none", over={"gflash": lambda *a: "garbage"})
    assert next(x for x in recs if x["kind"] == "read")["engine"] == "sonnet"


def test_cheap_never_for_handwritten_unknown_or_prescriptions(tmp_path, env):
    pages = [pg("h", handwritten=True, kannada=False), pg("u"), pg("k", handwritten=False, kannada=True), pg("rx", handwritten=False, kannada=False)]
    labels = {"h": "LAB_REPORT", "u": "LAB_REPORT", "k": "LAB_REPORT", "rx": "PRESCRIPTION"}
    engs, res, recs = run(tmp_path, env, pages, labels, cheap=True, flags="none")
    assert engs["gflash"].calls == [] and res["cheap_tried"] == 0


def test_doc_missing_required_after_cheap_pages_reverts_whole_doc_to_sonnet(tmp_path, env):
    flash = lambda s, i, u, n: answer("LAB_REPORT", TEXT, tests=False)      # identity fine, no tests anywhere in the document
    pages = [pg("a", doc_id="d", handwritten=False, kannada=False), pg("b", doc_id="d", handwritten=False, kannada=False)]
    engs, res, recs = run(tmp_path, env, pages, {"a": "LAB_REPORT", "b": "LAB_REPORT"}, cheap=True, flags="none", over={"gflash": flash})
    assert {r["engine"] for r in recs if r["kind"] == "read"} == {"sonnet"} and res["cheap_doc_reverted"] == 2


# ---- batch -------------------------------------------------------------------------------------------------------------
def test_batch_record_follows_cost_rules():
    sys_ = combined.system_prompt("LAB_REPORT")
    a, b = bt.build_record("R0000000001", sys_, b"jpegA"), bt.build_record("R0000000002", sys_, b"jpegB")
    ma, mb = a["modelInput"], b["modelInput"]
    assert ma["system"] == mb["system"]                                          # byte-identical constant prefix
    assert json.dumps(ma["system"]) == json.dumps(mb["system"])
    assert len(ma["system"]) == 1 and ma["system"][0]["cache_control"] == {"type": "ephemeral"} and ma["system"][0]["text"] == sys_   # cache point on the last (only) system block
    assert "temperature" not in ma and ma["anthropic_version"] == "bedrock-2023-05-31"
    assert ma["messages"][0]["content"][0]["type"] == "image" and ma["messages"][0]["content"][-1]["type"] == "text"
    assert a["recordId"] != b["recordId"] and len(a["recordId"]) == 11


class FakeS3:
    def __init__(self):
        self.files = {}

    def upload_file(self, path, bucket, key):
        self.files[(bucket, key)] = open(path, "rb").read()

    def get_paginator(self, name):
        s3 = self

        class P:
            def paginate(self, Bucket, Prefix):
                yield {"Contents": [{"Key": k} for (b, k) in s3.files if b == Bucket and k.startswith(Prefix)]}
        return P()

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.files[(Bucket, Key)])}


class FakeBedrock:
    def __init__(self, s3, status="Completed", answerer=None):
        self.s3, self.jobs, self.status, self.answerer = s3, {}, status, answerer

    def create_model_invocation_job(self, **kw):
        arn = f"arn:aws:bedrock:ap-south-1:000000000000:model-invocation-job/{len(self.jobs)}"
        self.jobs[arn] = kw
        return {"jobArn": arn}

    def get_model_invocation_job(self, jobIdentifier):
        kw = self.jobs[jobIdentifier]
        if self.status == "Completed":      # Bedrock writes <input name>.jsonl.out under the output prefix
            uri = kw["inputDataConfig"]["s3InputDataConfig"]["s3Uri"]
            bucket, key = uri[5:].split("/", 1)
            out = []
            for line in self.s3.files[(bucket, key)].decode().splitlines():
                rec = json.loads(line)
                out.append(json.dumps(self.answerer(rec)))
            ob, op = kw["outputDataConfig"]["s3OutputDataConfig"]["s3Uri"][5:].split("/", 1)
            self.s3.files[(ob, op + "jobid/" + os.path.basename(key) + ".out")] = "\n".join(out).encode()
        return {"status": self.status}


def mk_batch(tmp_path, env, n=3, answerer=None, status="Completed", pages=None):
    engs, meter, lim = mk(env)
    deferred = []
    o = str(tmp_path / "o.jsonl")
    pages = pages or [pg(f"p{i}", doc_id=f"d{i}", handwritten=(i % 2 == 0), kannada=False) for i in range(n)]
    labels = {p["id"]: "DISCHARGE_SUMMARY" for p in pages}
    runner = pipeline21.Runner21(o, engs, meter, lim, loader=lambda p: p.encode(), defer=deferred, flags="none", cheap=True)
    res = runner.run(pages, labels)
    s3 = FakeS3()
    b = bt.Batch(str(tmp_path / "work"), lambda p: p.encode(), s3=s3, bedrock=FakeBedrock(s3, status, answerer), meter=meter)
    return engs, meter, lim, runner, deferred, b, o, res, s3


def good(cls="DISCHARGE_SUMMARY", cache_read=0):
    def f(rec):
        return {"recordId": rec["recordId"], "modelInput": rec["modelInput"], "modelOutput": {
            "content": [{"type": "text", "text": answer(cls, TEXT)}], "stop_reason": "end_turn",
            "usage": {"input_tokens": 2000, "output_tokens": 1000, "cache_read_input_tokens": cache_read}}}
    return f


def test_batch_roundtrip_prepare_submit_poll_ingest(tmp_path, env, monkeypatch):
    for k in pipeline21.COMBINE:
        monkeypatch.setitem(pipeline21.COMBINE, k, True)      # the config table is editable: exercise the all-combined shape
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, answerer=good(cache_read=500))
    assert engs["sonnet"].calls == [] and engs["opus"].calls == [] and len(deferred) == 3        # nothing real-time: all deferred
    info = b.prepare(deferred)
    assert info["records"] == 3 and info["shards"] == 2                                          # one shard per model
    assert {s["engine"] for s in b.st["shards"]} == {"sonnet", "opus"}
    b.submit("bkt", "arn:aws:iam::000000000000:role/x")
    assert all(kw["modelId"].startswith("global.anthropic.") for kw in b.bedrock.jobs.values())
    assert set(b.poll().values()) == {"Completed"}
    runner.f = open(o, "a")
    stats = b.ingest(runner, runner.write)
    runner.f.close()
    recs = pipeline.read_jsonl(o)
    assert stats["ok"] == 3 and stats["docs_written"] == 3 and stats["redo_realtime"] == 0 and stats["cache_read_tokens"] == 1500
    reads, exts = [r for r in recs if r["kind"] == "read"], [r for r in recs if r["kind"] == "extract"]
    assert len(reads) == 3 and len(exts) == 3 and {r["text"] for r in reads} == {TEXT}
    assert {r["id"]: r["engine"] for r in reads} == {"p0": "opus", "p1": "sonnet", "p2": "opus"}
    # 50% of the real-time price: 2000 in + 1000 out
    assert reads[0]["cost_usd"] == pytest.approx(0.5 * (2000 * (5.0 if reads[0]["engine"] == "opus" else 3.0) + 1000 * (25.0 if reads[0]["engine"] == "opus" else 15.0)) / 1e6 + 0.5 * 500 * (5.0 if reads[0]["engine"] == "opus" else 3.0) * 0.1 / 1e6)
    assert set(exts[0]) == {"kind", "doc_id", "cls", "page_ids", "engine", "escalated", "escalation_reasons", "calls", "cost_usd", "confidence", "identity", "fields"}
    # ingesting again writes nothing more
    runner.f = open(o, "a")
    assert b.ingest(runner, runner.write)["docs_written"] == 0
    runner.f.close()
    assert len(pipeline.read_jsonl(o)) == len(recs)


def test_batch_bad_records_are_redone_realtime(tmp_path, env, monkeypatch):
    for k in pipeline21.COMBINE:
        monkeypatch.setitem(pipeline21.COMBINE, k, True)      # the config table is editable: exercise the all-combined shape
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)

    def answerer(rec):
        i = int(rec["recordId"][1:])
        if i == 0:
            return {"recordId": rec["recordId"], "modelInput": {}, "error": {"errorCode": 500, "errorMessage": "x"}}
        if i == 1:
            return {"recordId": rec["recordId"], "modelOutput": {"content": [{"type": "text", "text": "<transcription>cut"}], "stop_reason": "max_tokens", "usage": {"input_tokens": 10, "output_tokens": 8000}}}
        return good()(rec)
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, answerer=answerer)
    b.prepare(deferred); b.submit("bkt", "role"); b.poll()
    runner.f = open(o, "a")
    stats = b.ingest(runner, runner.write)
    runner.f.close()
    assert stats["redo_realtime"] == 2 and stats["docs_written"] == 3
    assert len(engs["sonnet"].calls) + len(engs["opus"].calls) == 2 and len([r for r in pipeline.read_jsonl(o) if r["kind"] == "read"]) == 3


def test_batch_waits_for_unfinished_job(tmp_path, env, monkeypatch):
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, status="InProgress")
    b.prepare(deferred); b.submit("bkt", "role")
    assert set(b.poll().values()) == {"InProgress"}
    runner.f = open(o, "a")
    assert b.ingest(runner, runner.write)["docs_written"] == 0
    runner.f.close()


def test_batch_too_small_shard_is_not_submitted(tmp_path, env):
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, n=2)
    info = b.prepare(deferred)
    assert info["shards_below_min_records"]
    b.submit("bkt", "role")
    assert b.bedrock.jobs == {} and {s["status"] for s in b.st["shards"]} == {"too_small_run_realtime"}


def test_batch_prepare_keeps_cheap_accepted_docs_realtime(tmp_path, env, monkeypatch):
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)
    pages = [pg("t", doc_id="dt", handwritten=False, kannada=False), pg("h", doc_id="dh", handwritten=True, kannada=False)]
    engs, meter, lim = mk(env)
    deferred = []
    o = str(tmp_path / "o.jsonl")
    res = pipeline21.Runner21(o, engs, meter, lim, loader=lambda p: p.encode(), defer=deferred, flags="none", cheap=True).run(pages, {"t": "LAB_REPORT", "h": "LAB_REPORT"})
    recs = pipeline.read_jsonl(o)
    assert [d["doc_id"] for d in deferred] == ["dh"] and {r["id"] for r in recs if r["kind"] == "read"} == {"t"}
    assert engs["sonnet"].calls == [] and len(engs["gflash"].calls) == 1


def test_batch_state_survives_restart(tmp_path, env, monkeypatch):
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env)
    b.prepare(deferred); b.submit("bkt", "role")
    b2 = bt.Batch(str(tmp_path / "work"), lambda p: p.encode(), s3=s3, bedrock=b.bedrock)
    assert b2.st == b.st and b2.prepare(deferred)["records"] == 0                    # nothing duplicated


# ---- ruled-table pages keep the two-call path -----------------------------------------------------------------------------
def grid_jpeg(table=True):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1200, 1600), "white")
    d = ImageDraw.Draw(im)
    if table:
        for k in range(45):
            d.line([(50, 60 + k * 33), (1150, 60 + k * 33)], fill="black", width=2)
        for k in range(50):
            d.line([(50 + k * 22, 60), (50 + k * 22, 1540)], fill="black", width=2)
    for k in range(30):
        d.text((60, 100 + k * 40), "Hemoglobin 12.1 g/dL normal", fill="black")
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


def test_is_tabular_detects_ruled_grids_only():
    assert qc.is_tabular(grid_jpeg(True)) and not qc.is_tabular(grid_jpeg(False)) and not qc.is_tabular(b"")


def split_resp(system, images, user, n):
    if system == rd.TRANSCRIBE_PROMPT:
        return TEXT
    c = cls_of_system(system)
    return answer(c, TEXT) if c else doc_json("DISCHARGE_SUMMARY")      # v2 extract prompt -> bare JSON


def test_table_page_on_sonnet_route_uses_two_calls(tmp_path, env):
    engs, meter, lim = mk(env, split_resp)
    o = str(tmp_path / "o.jsonl")
    pages = [pg("t", handwritten=False, kannada=False), pg("n", handwritten=False, kannada=False), pg("th", handwritten=True, kannada=False)]
    jp = {"/x/t.png": grid_jpeg(True), "/x/n.png": grid_jpeg(False), "/x/th.png": grid_jpeg(True)}
    res = pipeline21.Runner21(o, engs, meter, lim, loader=lambda p: jp[p], flags="none").run(pages, {i: "DISCHARGE_SUMMARY" for i in ("t", "n", "th")})
    recs = {r["id"]: r for r in pipeline.read_jsonl(o) if r["kind"] == "read"}
    assert recs["t"]["route_reason"] == "split_table" and recs["n"]["route_reason"] == "printed" and recs["th"]["engine"] == "opus" and recs["th"]["route_reason"] == "split_handwritten"
    assert res["split_table"] == 1 and res["split_handwritten"] == 1 and len(engs["sonnet"].calls) == 4 and len(engs["opus"].calls) == 1   # t: read+extract, n: combined; th: Opus read + Sonnet extract
    assert recs["t"]["text"] == TEXT


def test_batch_split_page_two_records_roundtrip(tmp_path, env, monkeypatch):
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)
    engs, meter, lim = mk(env, split_resp)
    o = str(tmp_path / "o.jsonl")
    deferred = []
    jp = {"/x/t.png": grid_jpeg(True)}
    runner = pipeline21.Runner21(o, engs, meter, lim, loader=lambda p: jp[p], flags="none", defer=deferred)
    runner.run([pg("t", handwritten=False, kannada=False)], {"t": "DISCHARGE_SUMMARY"})
    assert engs["sonnet"].calls == [] and deferred[0]["pages"][0]["split"] is True
    s3 = FakeS3()

    def answerer(rec):
        sysd = rec["modelInput"]["system"][0]["text"]
        txt = TEXT if sysd == rd.TRANSCRIBE_PROMPT else doc_json("DISCHARGE_SUMMARY")
        return {"recordId": rec["recordId"], "modelOutput": {"content": [{"type": "text", "text": txt}], "stop_reason": "end_turn", "usage": {"input_tokens": 2000, "output_tokens": 500}}}
    b = bt.Batch(str(tmp_path / "work"), lambda p: jp[p], s3=s3, bedrock=FakeBedrock(s3, "Completed", answerer))
    assert b.prepare(deferred)["records"] == 2
    b.submit("bkt", "role"); b.poll()
    runner.f = open(o, "a")
    stats = b.ingest(runner, runner.write)
    runner.f.close()
    recs = pipeline.read_jsonl(o)
    r = next(x for x in recs if x["kind"] == "read")
    assert stats["ok"] == 1 and stats["redo_realtime"] == 0 and r["text"] == TEXT and r["route_reason"] == "split"
    assert r["cost_usd"] == pytest.approx(2 * 0.5 * (2000 * 3.0 + 500 * 15.0) / 1e6)
    assert next(x for x in recs if x["kind"] == "extract")["identity"]["patient_name"]["value"] == "Asha Rao"


def test_estimate21_cheaper_than_v2_and_batch_is_half_of_tokens(tmp_path):
    from classifier.readextract import replay
    p = tmp_path / "l.jsonl"
    p.write_text("".join(json.dumps({"form_code": c}) + "\n" for c in ["DISCHARGE_SUMMARY"] * 3 + ["LAB_REPORT", "PRESCRIPTION", "BLANK_OR_STRUCK_THROUGH"]))
    v2, v21 = replay.estimate(str(p))["usd_per_1000"]["total"], replay.estimate21(str(p))
    assert v21["realtime_usd_per_1000"]["total"] < v2
    assert v21["batch_usd_per_1000"]["tokens"] == pytest.approx(v21["realtime_usd_per_1000"]["tokens"] / 2, abs=0.01)
    assert v21["batch_usd_per_1000"]["flags"] == v21["realtime_usd_per_1000"]["flags"]


def test_default_combine_table_is_printed_only():
    assert pipeline21.COMBINE == {"printed": True, "handwritten": False, "kannada": False, "table": False, "unknown": False}
    assert [pipeline21.page_type(*a) for a in ((False, False, False), (True, False, False), (False, True, True), (False, False, True), (None, None, False), (False, None, False))] == ["printed", "handwritten", "kannada", "table", "unknown", "unknown"]


def test_batch_cli_refuses_without_flag_and_names_the_iam(capsys):
    from classifier.readextract.__main__ import main
    assert main(["batch", "poll", "--work", "/nonexistent"]) == 3
    err = capsys.readouterr().err
    assert "iam:PassRole" in err and "docs/BEDROCK-BATCH-IAM.md" in err


def test_batch_submit_access_denied_gives_clear_error(tmp_path, env, monkeypatch):
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env)

    def deny(**kw):
        raise Exception("AccessDeniedException: not authorized to perform: iam:PassRole")
    b.bedrock.create_model_invocation_job = deny
    b.prepare(deferred)
    with pytest.raises(bt.BatchNotPermitted, match="BEDROCK-BATCH-IAM"):
        b.submit("bkt", "role")


def test_batch_hybrid_handwritten_extract_part_goes_to_sonnet_shard(tmp_path, env, monkeypatch):
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, pages=[pg("h", doc_id="dh", handwritten=True, kannada=False)])
    b.prepare(deferred)
    assert sorted((s["engine"], len(s["rids"])) for s in b.st["shards"]) == [("opus", 1), ("sonnet", 1)]


def test_batch_cost_prices_cache_write_at_1_25x():
    base = bt.batch_cost("sonnet", 1000, 0)
    assert bt.batch_cost("sonnet", 0, 0, cache_write=1000) == pytest.approx(base * 1.25)
    assert bt.batch_cost("sonnet", 0, 0, cache_read=1000) == pytest.approx(base * 0.1)
    rid, text, i, o, cr, tr, cc = bt.parse_output(json.dumps({"recordId": "R1", "modelOutput": {"content": [], "usage": {"input_tokens": 5, "output_tokens": 6, "cache_creation_input_tokens": 7, "cache_read_input_tokens": 8}}}))
    assert (i, o, cr, cc) == (5, 6, 8, 7)


def test_partially_completed_missing_records_are_redone(tmp_path, env, monkeypatch):
    monkeypatch.setattr(bt, "MIN_RECORDS", 1)
    for k in pipeline21.COMBINE:
        monkeypatch.setitem(pipeline21.COMBINE, k, True)
    engs, meter, lim, runner, deferred, b, o, res, s3 = mk_batch(tmp_path, env, answerer=good())
    b.prepare(deferred); b.submit("bkt", "role"); b.poll()
    for k, v in list(s3.files.items()):      # drop the last output line of every shard, as a PartiallyCompleted job can
        if k[1].endswith(".out"):
            lines = v.decode().splitlines()
            s3.files[k] = "\n".join(lines[:-1]).encode()
    for s in b.st["shards"]:
        s["status"] = "PartiallyCompleted"
    runner.f = open(o, "a")
    stats = b.ingest(runner, runner.write)
    runner.f.close()
    assert stats["docs_written"] == 3 and stats["redo_realtime"] >= 1
    assert sorted(r["id"] for r in pipeline.read_jsonl(o) if r["kind"] == "read") == ["p0", "p1", "p2"]


def test_budget_stop_mid_document_keeps_finished_reads(tmp_path, env):
    meter, lim = env
    engs, _, _ = mk(env)
    pages = [pg("p1", doc_id="d", handwritten=False, kannada=False), pg("p2", doc_id="d", handwritten=False, kannada=False)]
    meter.max_usd = 0.2          # room for one combined call's reservation, not two in sequence once the first is settled
    base = engs["sonnet"].responder
    n = {"k": 0}

    def f(system, images, user, c):
        n["k"] += 1
        if n["k"] == 2:
            meter.max_usd = meter.spent      # budget gone before page 2
        return base(system, images, user, c)
    engs["sonnet"].responder = f
    o = str(tmp_path / "o.jsonl")
    res = pipeline21.Runner21(o, engs, meter, lim, loader=lambda p: p.encode(), flags="none").run(pages, {"p1": "LAB_REPORT", "p2": "LAB_REPORT"})
    assert res["stopped_on_budget"] and "p1" in {r["id"] for r in pipeline.read_jsonl(o) if r["kind"] == "read"}
    assert pipeline.prior_spend(o) == pytest.approx(meter.spent, abs=1e-5)
