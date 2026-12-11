import sys, types, pytest
from classifier.readextract.engines import Bedrock, Gemini, CallFailed
from classifier.readextract.cost import CostMeter, Limiter, BudgetExceeded
from conftest import Fake

class RT:
    def __init__(self): self.kw = []
    def converse(self, **kw):
        self.kw.append(kw)
        return {"output": {"message": {"content": [{"text": "hello"}]}}, "usage": {"inputTokens": 100, "outputTokens": 10}}

def test_bedrock_cache_point_last_no_temperature_identical_prefix():
    rt = RT(); e = Bedrock("sonnet", Limiter(), CostMeter(), client=rt)
    e.invoke("SYS", [b"a"]); e.invoke("SYS", [b"b", b"c"], "other user text")
    s0, s1 = rt.kw[0]["system"], rt.kw[1]["system"]
    assert s0 == s1 == [{"text": "SYS"}, {"cachePoint": {"type": "default"}}]
    assert "temperature" not in rt.kw[0]["inferenceConfig"]
    assert rt.kw[0]["modelId"] == "global.anthropic.claude-sonnet-5-5"
    assert len(rt.kw[1]["messages"][0]["content"]) == 3

def test_bedrock_profile_name_passed(monkeypatch):
    seen = {}
    class S:
        def __init__(self, profile_name=None): seen["p"] = profile_name
        def client(self, svc, region_name=None, config=None): seen["r"] = region_name; seen["cfg"] = config; return RT()
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(Session=S))
    monkeypatch.setitem(sys.modules, "botocore", types.ModuleType("botocore"))
    monkeypatch.setitem(sys.modules, "botocore.config", types.SimpleNamespace(Config=lambda **kw: kw))
    Bedrock("opus", Limiter(), CostMeter())
    assert (seen["p"], seen["r"]) == ("page-classifier", "ap-south-1")
    assert seen["cfg"]["retries"]["max_attempts"] == 1 and seen["cfg"]["read_timeout"] >= 300   # finding 7
    Bedrock("opus", Limiter(), CostMeter(), profile="other")
    assert seen["p"] == "other"

def test_gemini_thinking_budget_zero(monkeypatch):
    got = {}
    class Cfg:
        def __init__(self, **kw): got.update(kw)
    types_m = types.SimpleNamespace(Part=types.SimpleNamespace(from_bytes=lambda data, mime_type: ("img", mime_type)), GenerateContentConfig=Cfg,
                                    ThinkingConfig=lambda thinking_budget: ("think", thinking_budget))
    for k, v in {"google": types.ModuleType("google"), "google.genai": types.SimpleNamespace(types=types_m), "google.genai.types": types_m}.items():
        monkeypatch.setitem(sys.modules, k, v)
    class M:
        def generate_content(self, model, contents, config):
            return types.SimpleNamespace(text="{}", usage_metadata=types.SimpleNamespace(prompt_token_count=5, candidates_token_count=2, thoughts_token_count=0))
    Gemini(Limiter(), CostMeter(), client=types.SimpleNamespace(models=M())).invoke("S", [b"x"])
    assert got["thinking_config"] == ("think", 0) and got["system_instruction"] == "S"

def test_failed_answers_retry_then_raise_and_cost_counted(env):
    meter, lim = env; sleeps = []
    e = Fake("sonnet", lim, meter, lambda *a: "", sleep=sleeps.append)   # empty answers: tokens billed, not a result
    with pytest.raises(CallFailed) as ei: e.invoke("S", [b"x"])
    assert len(e.calls) == 3 and sleeps == [2.0, 4.0] and ei.value.cost_usd > 0
    assert meter.by_engine["sonnet"]["calls"] == 3

def test_invalid_then_valid(env):
    meter, lim = env
    e = Fake("sonnet", lim, meter, lambda s, i, u, n: "bad" if n == 1 else "good")
    assert e.invoke("S", [b"x"], validate=lambda t: t == "good").text == "good"
    e2 = Fake("sonnet", lim, meter, lambda s, i, u, n: RuntimeError("503") if n < 3 else "ok")
    assert e2.invoke("S", [b"x"]).attempts == 3

def test_cost_values(env):
    meter, lim = env
    r = Fake("sonnet", lim, meter, lambda *a: "x", tok=(1_000_000, 100_000)).invoke("S", [b"x"])
    assert abs(r.cost_usd - (3.0 + 1.5)) < 1e-9
    r = Fake("gflash", lim, meter, lambda *a: "x", tok=(1_000_000, 100_000)).invoke("S", [b"x"])
    assert abs(r.cost_usd - (0.30 + 0.25)) < 1e-9


def test_medgemma_ft_engine_contract_and_router_override():
    from classifier.readextract.engines import MedGemmaFT
    from classifier.readextract import router
    calls = []
    class C:
        class infer:
            @staticmethod
            def remote(system, user, jpegs, max_tokens):
                calls.append((system, user, len(jpegs), max_tokens)); return {"text": "hello", "in_tok": 1200, "out_tok": 300, "finish": "stop"}
    meter = CostMeter(); e = MedGemmaFT(Limiter(), meter, client=C())
    r = e.invoke("SYS", [b"a"])
    assert (r.text, r.engine, r.in_tok, r.out_tok) == ("hello", "medgemma-ft", 1200, 300) and calls[0][:3] == ("SYS", "Process this page.", 1)
    assert 0 < r.cost_usd < 0.01 and meter.by_engine["medgemma-ft"]["calls"] == 1
    class T(C):
        class infer:
            @staticmethod
            def remote(*a): return {"text": "cut", "in_tok": 10, "out_tok": 8000, "finish": "length"}
    import pytest
    with pytest.raises(CallFailed) as ex: MedGemmaFT(Limiter(), CostMeter(), client=T()).invoke("S", [b"a"])
    assert ex.value.truncated
    assert router.read_engine(False, False)[0] == "sonnet"
    router.OVERRIDES["read"] = {"printed": "medgemma-ft"}; router.OVERRIDES["extract"] = {"LAB_REPORT": ("medgemma-ft", None)}
    try:
        assert router.read_engine(False, False) == ("medgemma-ft", "printed") and router.read_engine(True, False)[0] == "opus"
        assert router.extract_plan("LAB_REPORT") == ("medgemma-ft", None) and router.extract_plan("PRESCRIPTION") == ("sonnet", None)
    finally:
        router.OVERRIDES["read"] = {}; router.OVERRIDES["extract"] = {}
