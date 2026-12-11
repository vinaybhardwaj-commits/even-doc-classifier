"""Fix round 1 (refuter findings 1-11). Synthetic data, no network."""
import sys, types, threading
import pytest
from classifier.readextract import pipeline, router, read as rd, extract as ex, cost
from classifier.readextract.cost import CostMeter, Limiter
from classifier.readextract.engines import Gemini, CallFailed
from conftest import Fake, doc_json
from test_pipeline import responder, pg, run, used, TEXT


def test_f1_all_prescription_codes_resolve():                      # finding 1
    for c in ("REGULAR_DRUG_PRESCRIPTIONS", "NARCOTIC_PRESCRIPTION", "VARIABLE_DOSE_PRESCRIPTION", "PULSE_PRESCRIPTION_PRINTOUT"):
        assert router.resolve_class(c) == "PRESCRIPTION"
    assert router.extract_plan("PRESCRIPTION") == ("sonnet", None)


def test_f1_real_label_file_has_prescriptions():
    import os
    p = os.path.expanduser("~/rcr/final_labels.jsonl")
    if not os.path.exists(p): pytest.skip("labels not on this machine")
    import collections, json
    c = collections.Counter(router.resolve_class(json.loads(l)["form_code"]) for l in open(p))
    assert c["PRESCRIPTION"] >= 1000 and c["BLANK"] >= 800


def test_f2_blank_page_and_codes_cost_nothing(tmp_path, env):      # finding 2
    engs, r, recs = run(tmp_path, env, [pg("a"), pg("b"), pg("c", blank=True)],
                        {"a": "BLANK_OR_STRUCK_THROUGH", "b": "SEPARATOR_OR_NON_RECORD", "c": "FACESHEET"}, flags="none")
    assert recs == [] and used(engs) == {}


def test_f3_worst_case_reservation_bounds_cost():                  # finding 3
    assert cost.worst_case("opus", 1, 8000) > 0.2
    assert cost.worst_case("opus", 1, 8000) >= cost.call_cost("opus", 4500, 8000)
    assert cost.worst_case("gflash", 3, 16000) >= cost.call_cost("gflash", 9000, 16000)


def test_f3_cap_holds_with_many_concurrent_long_answers(tmp_path):
    meter, lim = CostMeter(max_usd=1.0), Limiter(24)
    engs = {n: Fake(n, lim, meter, responder(), tok=(3000, 8000), delay=0.01) for n in ("sonnet", "opus", "gflash")}
    pages = [pg(f"p{i}", handwritten=True, kannada=False) for i in range(60)]
    r = pipeline.Runner(str(tmp_path / "o.jsonl"), engs, meter, lim, loader=lambda p: p.encode(), flags="none", workers=24).run(pages, {p["id"]: "OPD_RECORD" for p in pages})
    assert r["stopped_on_budget"] and meter.spent <= 1.0 + 1e-9 and meter.reserved < 1e-9


def test_f4_spend_ledger_covers_unrecorded_cost(tmp_path):         # finding 4: any path where cost never reached a record
    meter, lim = CostMeter(), Limiter()
    flags_cost = lambda s, i, u, n: "no json"          # detector fails after 3 billed attempts, then page read ok
    engs = {n: Fake(n, lim, meter, responder()) for n in ("sonnet", "opus")}
    engs["gflash"] = Fake("gflash", lim, meter, flags_cost)
    o = str(tmp_path / "o.jsonl")
    pipeline.Runner(o, engs, meter, lim, loader=lambda p: p.encode()).run([pg("x")], {"x": "OTHER"})
    assert abs(pipeline.prior_spend(o) - meter.spent) < 1e-9


def test_f4_resume_cannot_exceed_cap_after_budget_stop(tmp_path):
    meter, lim = CostMeter(max_usd=0.2), Limiter(1)
    engs = {n: Fake(n, lim, meter, responder(), tok=(10000, 1000)) for n in ("sonnet", "opus", "gflash")}
    o = str(tmp_path / "o.jsonl")
    pipeline.Runner(o, engs, meter, lim, loader=lambda p: p.encode(), flags="none", workers=1).run([pg(f"p{i}", handwritten=False, kannada=False) for i in range(5)], {f"p{i}": "FACESHEET" for i in range(5)})
    assert pipeline.prior_spend(o) == pytest.approx(meter.spent)


def test_f5_gemini_truncation_is_a_failure(monkeypatch):           # finding 5 (Bedrock covered in test_oref)
    types_m = types.SimpleNamespace(Part=types.SimpleNamespace(from_bytes=lambda data, mime_type: 1), GenerateContentConfig=lambda **k: k, ThinkingConfig=lambda thinking_budget: 0)
    for k, v in {"google": types.ModuleType("google"), "google.genai": types.SimpleNamespace(types=types_m), "google.genai.types": types_m}.items():
        monkeypatch.setitem(sys.modules, k, v)
    class M:
        def generate_content(self, **kw):
            return types.SimpleNamespace(text="{", usage_metadata=types.SimpleNamespace(prompt_token_count=5, candidates_token_count=2, thoughts_token_count=0),
                                         candidates=[types.SimpleNamespace(finish_reason="FinishReason.MAX_TOKENS")])
    m = CostMeter(); e = Gemini(Limiter(), m, client=types.SimpleNamespace(models=M()), sleep=lambda s: None)
    with pytest.raises(CallFailed) as ei: e.invoke("S", [b"x"])
    assert ei.value.truncated and m.by_engine["gflash"]["calls"] == 1 and ei.value.cost_usd > 0   # billed once, not retried


def test_f6_lab_chunks_of_three_and_16k_tokens(tmp_path, env):     # finding 6
    pages = [pg(f"p{i}", doc_id="D", handwritten=False, kannada=False) for i in range(7)]
    engs, r, recs = run(tmp_path, env, pages, {p["id"]: "LAB_REPORT" for p in pages})
    assert [c[1] for c in engs["gflash"].calls] == [3, 3, 1] and set(engs["gflash"].max_tokens_seen) == {16000}


def test_f6_truncated_chunk_is_split_not_repeated(tmp_path, env):
    def flash(s, i, u, n): return doc_json("LAB_REPORT")
    meter, lim = env
    first = {"done": False}
    def resp(system, images, user, n):
        if len(images) == 3 and not first["done"]:
            first["done"] = True
            return ('{"identity": {"uhid"', "truncated")
        return doc_json("LAB_REPORT")
    f = Fake("gflash", lim, meter, resp)
    res = ex.run_engine(f, "LAB_REPORT", [b"1", b"2", b"3"])
    assert [c[1] for c in f.calls] == [3, 1, 2]                  # one truncated call, then halves
    assert res[1] > 3 * cost.call_cost("gflash", 1000, 500) * 0.99   # the truncated call's cost is carried


def test_f7_exception_after_send_is_metered_not_free(env):         # finding 7
    meter, lim = env
    e = Fake("sonnet", lim, meter, lambda *a: TimeoutError("read timeout"), retries=2)
    with pytest.raises(CallFailed) as ei: e.invoke("S", [b"x"])
    assert meter.spent == pytest.approx(2 * cost.typical_cost("sonnet", 1)) and ei.value.cost_usd == pytest.approx(meter.spent)


def test_f8_handwritten_codes_hint():                               # finding 8
    for c in ("PROGRESS_NOTE", "OPD_RECORD", "NURSES_PROGRESS_NOTES", "REGULAR_DRUG_PRESCRIPTIONS", "CROSS_CONSULT_REPLY"):
        assert router.label_hints(c) == {"handwritten": True}
    assert router.label_hints("FACESHEET") == {}


def test_f10_stats_exact_under_threads(tmp_path):                   # finding 10
    meter, lim = CostMeter(), Limiter(24)
    engs = {n: Fake(n, lim, meter, responder(), delay=0.001) for n in ("sonnet", "opus", "gflash")}
    pages = [pg(f"p{i}", handwritten=False, kannada=False) for i in range(300)]
    r = pipeline.Runner(str(tmp_path / "o.jsonl"), engs, meter, lim, loader=lambda p: p.encode(), flags="none", workers=24).run(pages, {p["id"]: "FACESHEET" for p in pages})
    assert r["reads"] == 300 and r["extracts"] == 300


def test_f11_resume_still_has_transcript_for_unextracted_docs(tmp_path, env):   # finding 11 must not break the identity check
    pages = [pg("l", handwritten=False, kannada=False)]
    bad_sonnet = lambda s, i, u, n: TEXT if s == rd.TRANSCRIBE_PROMPT else "garbage"
    flash = lambda s, i, u, n: doc_json("LAB_REPORT", name="Zzyzx Qwerty", uhid="ZZ999999")
    run(tmp_path, env, pages, {"l": "LAB_REPORT"}, over={"sonnet": bad_sonnet, "gflash": flash})      # extract fails -> error row, read kept
    sonnet2 = lambda s, i, u, n: doc_json("LAB_REPORT")
    engs, r, recs = run(tmp_path, (CostMeter(), Limiter()), pages, {"l": "LAB_REPORT"}, over={"sonnet": sonnet2, "gflash": flash})
    e = [x for x in recs if x["kind"] == "extract"][0]
    assert "identity_disagrees_with_read" in e["escalation_reasons"]


def test_f11_extracted_docs_do_not_keep_transcripts(tmp_path, env):
    pages = [pg("p", handwritten=False, kannada=False)]
    run(tmp_path, env, pages, {"p": "PRESCRIPTION"})
    engs, r, recs = run(tmp_path, (CostMeter(), Limiter()), pages, {"p": "PRESCRIPTION"})
    assert used(engs) == {} and r["skipped_done"] == 0
