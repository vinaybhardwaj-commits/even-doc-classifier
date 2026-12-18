"""Routing config: default = today's chains, validation, fallback, shadow mode, repo/ref override, batch wiring."""
import json, os, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import routing as RT, batch as B
from . import test_batch as TB


def cfg(**stages):
    return RT.Routing({"version": 9, "medgemma": {"enabled": True, "adapters": {"medgemma_c": "classify"}}, "stages": stages})


def test_default_is_todays_behaviour():
    r = RT.load()
    assert r.chain("classify") == ["title_rule", "panel"] and r.chain("read") == ["sonnet", "opus"] and r.chain("read", "handwritten") == ["opus"] and r.chain("read", "kannada") == ["opus"]
    assert not r.medgemma_enabled and all(not r.shadow(s) for s in RT.STAGES) and not any(r.primary_uses_medgemma(s) for s in RT.STAGES)


def test_ref_override_replaces_repo_default(tmp_path):
    (tmp_path / "routing.yaml").write_text("version: 2\nstages:\n  classify: {chain: [title_rule, panel], shadow: ['medgemma_c:v1']}\n")
    r = RT.load(ref_dir=str(tmp_path)); assert r.version == 2 and r.shadow("classify") == ["medgemma_c:v1"] and r.digest != RT.load().digest
    assert RT.load(ref_dir=str(tmp_path / "none")).version == 1


@pytest.mark.parametrize("stages", [{"classify": {"chain": ["medgemma_c"]}}, {"classify": {"chain": ["medgemma_r:v1"]}}, {"read": {"chain": ["bogus"]}}, {"nope": {"chain": []}}, {"read": {"chain": ["opus", "opus"]}}])
def test_bad_config_is_refused(stages):
    with pytest.raises(RT.RoutingError): RT.Routing({"stages": stages})


def test_fallback_unsure_error_and_below_bar():
    r = cfg(classify={"chain": ["medgemma_c:v1", "panel"]}, read={"chain": ["medgemma_r:v2", "sonnet", "opus"], "min_confidence": 0.8})
    be = {"medgemma_c": lambda p: {"answer": "UNSURE"}, "panel": lambda p: {"answer": "DISCHARGE_SUMMARY"},
          "medgemma_r": lambda p: {"answer": "text", "confidence": 0.5}, "sonnet": lambda p: (_ for _ in ()).throw(TimeoutError()), "opus": lambda p: {"answer": "text2", "confidence": 0.9}}
    o = RT.Router(r, be).run("classify", {"id": "p"}); assert (o["answer"], o["backend"]) == ("DISCHARGE_SUMMARY", "panel") and [t["outcome"] for t in o["tried"]] == ["unsure", "used"]
    o = RT.Router(r, be).run("read", {"id": "p"}); assert (o["backend"], o["version"]) == ("opus", None) and [t["outcome"] for t in o["tried"]] == ["below_bar", "error:TimeoutError", "used"]
    be["medgemma_c"] = lambda p: {"answer": "OPD_RECORD"}
    o = RT.Router(r, be).run("classify", {"id": "p"}); assert (o["backend"], o["version"], o["answer"]) == ("medgemma_c", "v1", "OPD_RECORD")


def test_nothing_answers_gives_none_and_page_type_chain():
    r = cfg(read={"chain": ["sonnet", "opus"], "page_types": {"handwritten": ["opus"]}}); seen = []
    be = {"sonnet": lambda p: seen.append("s") or {"answer": None}, "opus": lambda p: seen.append("o") or {"answer": None}}
    o = RT.Router(r, be).run("read", {"id": "p"}, "handwritten"); assert o["answer"] is None and o["backend"] is None and seen == ["o"]


def test_disabled_medgemma_is_never_called_even_as_shadow():
    r = RT.Routing({"medgemma": {"enabled": False}, "stages": {"classify": {"chain": ["title_rule"], "shadow": ["medgemma_c:v1"]}}}); called = []
    be = {"title_rule": lambda p: {"answer": "X"}, "medgemma_c": lambda p: called.append(1) or {"answer": "Y"}}
    assert RT.Router(r, be).run("classify", {"id": "p"})["answer"] == "X" and not called
    assert RT.run_shadow(r, "classify", [{"id": "p"}], lambda row: "X", be, "/nonexistent/x.jsonl")["skipped"] == "medgemma disabled" and not called
    with pytest.raises(RT.BackendDisabled): RT.MedGemma("medgemma_c:v1", r)({"id": "p"})


def test_shadow_logs_disagreement_and_does_not_change_answer(tmp_path):
    r = cfg(classify={"chain": ["panel"], "shadow": ["medgemma_c:v1"]}); logs = []
    be = {"panel": lambda p: {"answer": "A"}, "medgemma_c": lambda p: {"answer": "B" if p["id"] == "2" else "A"}}
    o = RT.Router(r, be, log=logs.append).run("classify", {"id": "2"}); assert o["answer"] == "A" and logs[0]["agree"] is False and logs[0]["shadow_answer"] == "B"
    out = tmp_path / "s.jsonl"; rows = [{"id": "1", "form_code": "A"}, {"id": "2", "form_code": "A"}]
    res = RT.run_shadow(r, "classify", rows, lambda x: x["form_code"], be, str(out)); assert (res["pages"], res["disagreements"]) == (2, 1)
    assert [json.loads(l)["page"] for l in open(out)] == ["2"]


def test_medgemma_stub_needs_endpoint_and_posts_adapter():
    r = cfg(classify={"chain": ["medgemma_c:v3"]}); sent = []
    with pytest.raises(RT.BackendDisabled): RT.MedGemma("medgemma_c:v3", r, env={})({"id": "p"})
    m = RT.MedGemma("medgemma_c:v3", r, post=lambda u, b: sent.append((u, b)) or {"answer": "Z"}, env={"MODAL_MEDGEMMA_URL": "https://x"})
    assert m({"id": "p", "image": b"i"})["answer"] == "Z" and sent[0][1]["adapter"] == "classify" and sent[0][1]["version"] == "v3"


def test_batch_records_routing_and_backends_and_refuses_medgemma_primary(tmp_path):
    inbox, mirror = TB.world(tmp_path); calls = TB.Calls()
    rc, s = TB.go(tmp_path, calls, inbox, mirror, extra=["--routing", "legacy"])      # the old default is now selected explicitly (production default = mrd-live)
    assert rc == 0 and s["routing"]["stages"]["classify"]["chain"] == ["title_rule", "panel"] and "backends" in s["counts"] and s["counts"]["backends"]["routing_version"] == 1
    (tmp_path / "r.yaml").write_text("version: 3\nmedgemma: {enabled: true}\nstages:\n  classify: {chain: ['medgemma_c:v1', panel]}\n")
    inbox, mirror = TB.world(tmp_path / "w2"); calls = TB.Calls()
    rc, s = TB.go(tmp_path / "w2", calls, inbox, mirror, extra=["--routing", str(tmp_path / "r.yaml")])
    assert rc == 1 and not calls and "primary path" in s["errors"][-1]["error"]
