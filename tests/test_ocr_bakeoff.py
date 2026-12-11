import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest
from classifier.ocr import metrics, engines, bench, score, cls_ab

def test_cer_wer_normalised():
    assert metrics.cer("Hello   WORLD", "hello world") == 0
    assert metrics.cer("abcd", "abce") == pytest.approx(0.25)
    assert metrics.wer("a b c", "a x c") == pytest.approx(1 / 3)

def test_kannada_cer_none_without_kannada():
    assert metrics.kannada_cer("abc", "abc") is None
    assert metrics.kannada_cer("ಕನ್ನಡ", "ಕನ್ನಡ") == 0
    assert metrics.kannada_cer("", "ಕನ್ನಡ") == 1

def test_field_hits():
    ref = {"uhid": "EH12 3456", "ip_number": "IP/99", "dates": ["05/03/2026"], "drug_names": ["Paracetamol"]}
    h, t = metrics.field_hits(ref, "UHID EH123456 ip 99 on 5-3-26 Tab Paracetmol 500")
    assert (h, t) == (4, 4)
    assert metrics.field_hits(ref, "nothing here") == (0, 4)
    assert metrics.field_hits({}, "x") == (0, 0)

def test_row_preservation():
    ref = "Name | Dose\nParacetamol | 500mg\nplain"
    assert metrics.row_preservation("Name Dose\nParacetamol 500 mg", ref) == 1.0
    assert metrics.row_preservation("zzz", ref) == 0.0
    assert metrics.row_preservation("x", "no rows") is None

class FakeBedrock:
    def __init__(self): self.calls = []
    def converse(self, **kw):
        self.calls.append(kw)
        return {"output": {"message": {"content": [{"text": "TEXT"}]}}, "usage": {"inputTokens": 10, "outputTokens": 5}}

def test_bedrock_adapter_cache_point_and_no_temperature_for_anthropic():
    fb = FakeBedrock(); e = engines.Bedrock("opus", client=fb); r = e.transcribe(b"x")
    kw = fb.calls[0]
    assert r["text"] == "TEXT" and r["in_tok"] == 10 and r["out_tok"] == 5
    assert kw["system"][-1] == {"cachePoint": {"type": "default"}}
    assert "temperature" not in kw["inferenceConfig"]
    engines.Bedrock("qwen3vl", client=fb).transcribe(b"x")
    assert fb.calls[1]["inferenceConfig"]["temperature"] == 0
    assert all("cachePoint" not in s for s in fb.calls[1]["system"])

def test_engine_retries_then_reports_error(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    class Bad(engines.Engine):
        name = "bad"
        def call(self, j, p): raise RuntimeError("boom")
    assert "boom" in Bad().transcribe(b"x")["error"]

class FakeEngine(engines.Engine):
    name = "fake"
    def call(self, j, p): return "txt " + p[:3], 1, 1

def test_bench_resumable(tmp_path, monkeypatch):
    ids = [("a", "s1"), ("b", "s1")]
    e = FakeEngine(); loader = lambda i: b"img"
    assert bench.run(e, "text", 2, ids=ids, outdir=str(tmp_path), loader=loader) == (0, 2)
    assert bench.run(e, "text", 2, ids=ids, outdir=str(tmp_path), loader=loader) == (0, 0)  # nothing left to do
    assert len(open(tmp_path / "fake.text.jsonl").readlines()) == 2

def test_score_engine_per_stratum():
    ref = {"a": "hello world", "b": "foo bar"}
    text = {"a": {"text": "hello world", "in_tok": 1000000, "out_tok": 0, "latency_s": 2.0}, "b": {"text": "foo baz", "in_tok": 0, "out_tok": 0, "latency_s": 4.0}}
    r = score.score_engine("opus", ref, text, {}, {"a": "s1", "b": "s2"}, prices={"opus": (5.0, 25.0)})
    assert r["s1"]["cer"] == 0 and r["s2"]["cer"] > 0 and r["ALL"]["n"] == 2
    assert r["s1"]["cost_per_page"] == pytest.approx(5.0) and r["ALL"]["latency_s"] == pytest.approx(3.0)
    assert "|" in score.table({"opus": r}, ["ALL"])

def test_cls_ab_prompt_and_score():
    assert cls_ab.build_prompt("BASE") == "BASE" and "<ocr>" in cls_ab.build_prompt("BASE", "words")
    s = cls_ab.score({"a": "X", "b": "Y"}, {"a": "X", "b": "Z"}, {"a": "X"})
    assert s["final_labels"]["acc"] == 0.5 and s["blind_key"] == {"n": 1, "acc": 1.0}

def test_strata_sizes():
    from classifier.ocr import sample
    assert sum(n for n, _ in sample.STRATA.values()) == 150  # + 30 poor + 20 kannada = 200

def test_even_prod_falls_back_to_docai_only_without_text_layer():
    d = engines.DocAI(client=lambda b: "OCR")
    assert engines.EvenProd(d, fitz_fn=lambda b: "layer").call(b"x", "")[0] == "layer"
    assert engines.EvenProd(d, fitz_fn=lambda b: "  ").call(b"x", "")[0] == "OCR"
    assert engines.DocAI(client=lambda b: "t").name == "docai"
