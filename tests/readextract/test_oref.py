"""Refuter tests (read-extract-v2-oref). Each xfail(strict=True) documents a defect in the build; it turns into an
XPASS failure once the defect is fixed, so the marker must then be removed. Synthetic data only, no network."""
import json, pytest
from classifier.readextract import pipeline, router, read as rd, schemas
from classifier.readextract.cost import CostMeter, Limiter
from classifier.readextract.engines import Bedrock, CallFailed
from conftest import Fake, doc_json
from test_pipeline import responder, pg, run, used


# ---- routing on real EHRC form codes ----------------------------------------------------------------------------
@pytest.mark.parametrize("code", ["BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD"])
def test_blank_form_codes_are_not_read_or_extracted(code):
    cls = router.resolve_class(code)
    assert not router.reads(cls) and router.extract_plan(cls) is None


@pytest.mark.parametrize("code", ["REGULAR_DRUG_PRESCRIPTIONS", "NARCOTIC_PRESCRIPTION"])
def test_prescription_form_codes_get_prescription_schema(code):
    assert router.resolve_class(code) == "PRESCRIPTION"


def test_page_marked_blank_is_not_sent_to_a_model(tmp_path, env):
    engs, r, recs = run(tmp_path, env, [pg("b", blank=True, handwritten=False, kannada=False)], {"b": "ID_DOCUMENT_COPY"}, flags="none")
    assert used(engs) == {}


# ---- cost cap ----------------------------------------------------------------------------------------------------
def test_cap_holds_when_answer_costs_more_than_estimate(env):
    meter, lim = CostMeter(max_usd=0.10), Limiter()
    opus = Fake("opus", lim, meter, lambda *a: "long transcription", tok=(3000, 8000))   # 0.015 + 0.20 = $0.215, est 0.08
    try:
        opus.invoke(rd.TRANSCRIBE_PROMPT, [b"x"])
    except Exception:
        pass
    assert meter.spent <= meter.max_usd


def test_prior_spend_matches_meter_when_cap_hits_mid_retry(tmp_path):
    meter, lim = CostMeter(max_usd=0.15), Limiter()
    # first read attempt returns an empty (billed) answer costing 0.045; the retry's worst-case reservation then exceeds the cap
    engs = {n: Fake(n, lim, meter, lambda s, i, u, k: "" if s == rd.TRANSCRIBE_PROMPT else doc_json("OTHER"), tok=(10000, 1000))
            for n in ("sonnet", "opus", "gflash")}
    o = str(tmp_path / "o.jsonl")
    r = pipeline.Runner(o, engs, meter, lim, loader=lambda p: b"j", flags="none").run([pg("p", handwritten=False, kannada=False)], {"p": "OTHER"})
    assert r["stopped_on_budget"] and meter.spent > 0
    assert abs(pipeline.prior_spend(o) - meter.spent) < 1e-9


def test_primary_extract_cost_recorded_when_escalation_hits_cap(tmp_path):
    # read and Flash fit under the cap; the Sonnet escalation's worst-case reservation (0.25) does not
    meter, lim = CostMeter(max_usd=0.25), Limiter()
    resp = responder(cls_json={"LAB_REPORT": doc_json("LAB_REPORT", tests=False)})          # missing tests -> escalate
    engs = {n: Fake(n, lim, meter, resp, tok=(1000, 100)) for n in ("sonnet", "opus", "gflash")}
    o = str(tmp_path / "o.jsonl")
    r = pipeline.Runner(o, engs, meter, lim, loader=lambda p: b"j", flags="none").run([pg("q", doc_id="D", handwritten=False, kannada=False)], {"q": "LAB_REPORT"})
    assert r["stopped_on_budget"]
    assert len(engs["gflash"].calls) == 1 and meter.by_engine["gflash"]["usd"] > 0
    assert abs(pipeline.prior_spend(o) - meter.spent) < 1e-9          # Flash cost must be in out.jsonl for resume


# ---- failed answers / truncation ---------------------------------------------------------------------------------
def test_truncated_bedrock_read_is_not_a_result():
    class RT:
        def converse(self, **kw):
            return {"output": {"message": {"content": [{"text": "| test | value |\n| Hb | 1"}]}}, "stopReason": "max_tokens",
                    "usage": {"inputTokens": 2000, "outputTokens": 8000}}
    e = Bedrock("sonnet", Limiter(), CostMeter(), client=RT(), sleep=lambda s: None)
    with pytest.raises(CallFailed):
        e.invoke(rd.TRANSCRIBE_PROMPT, [b"x"])


def test_truncated_extract_json_is_not_retried_identically(tmp_path, env):
    """Finding 6: a deterministic truncation costs one call per engine per run (no identical retry), not 3 + 3."""
    trunc = lambda s, i, u, n: "TRANSCRIPT" if s == rd.TRANSCRIBE_PROMPT else ('{"identity": {"uhid": "X1", "patient_name": "A', "truncated")
    pages = [pg("p", doc_id="D", handwritten=False, kannada=False)]
    engs, r, recs = run(tmp_path, env, pages, {"p": "LAB_REPORT"}, resp=trunc)
    assert used(engs) == {"sonnet": 2, "gflash": 1}          # 1 read + 1 Flash + 1 Sonnet escalation
    assert [x["stage"] for x in recs if x["kind"] == "error"] == ["extract"]
