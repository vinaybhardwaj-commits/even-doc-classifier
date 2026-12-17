"""C10 cascade in the classify stage with a fake Modal backend: confident / unsure / error / timeout -> pipeline fallback; thresholds; summary fields; guard for read."""
import json, math, os, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import classify, c10 as K, routing as RT, batch as B
from classifier.run.config import read_jsonl
from . import test_classify as TC, test_batch as TB
import classifier.pipeline.common as C

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "routing")
SYS = open(os.path.join(ROOT, "c10-system-prompt.txt")).read()


def reply(code, conf, title=None):
    """a Modal result with token log-probs whose form_code value has probability `conf`"""
    text = json.dumps({"form_code": code, "blank": False, "title_text": title})
    pre = '{"form_code": "'; lp = math.log(conf)
    toks = [[pre, -0.0, {}], [code, lp, {}], ['", "blank": false, "title_text": ' + json.dumps(title) + "}", -0.0, {}]]
    return {"text": text, "tok_lps": toks, "finish": "stop"}


class FakeModal:
    def __init__(self, answers): self.answers, self.stats, self.calls = answers, {"batches": 1, "failed_batches": 0, "gpu_s": 1.5, "wall_s": 2.0}, []
    def classify(self, items):
        self.calls.append([i for i, _ in items]); return {i: (self.answers[i](i) if callable(self.answers[i]) else self.answers[i]) for i, _ in items}


def thr(**groups): return K.Thresholds({"groups": groups, "counts": {}, "global_thr": 0.9, "metric": "conf_seq", "target": 0.95})


def test_thresholds_load_files_and_rule():
    for n in (95, 97):
        t = K.Thresholds.load(os.path.join(ROOT, f"c10-thresholds-{n}.json")); assert t.target == n / 100 and t.digest and t.metric == "conf_seq"
    t = K.Thresholds({"groups": {"ADMISSION_SLIP": 0.5, "U": 0.99, "T": 0.6}, "counts": {"ADMISSION_SLIP": 100, "RARE": 3}, "global_thr": 0.9})
    assert t.decide("ADMISSION_SLIP", 0.5) == ("ADMISSION_SLIP", None) and t.decide("ADMISSION_SLIP", 0.49) == ("UNSURE", "unsure_threshold")
    assert t.decide("RARE", 0.7, "A title") == ("UNSURE", "unsure_threshold") or t.decide("RARE", 0.7, "A title")[0] == "RARE"      # RARE < MIN_N -> group T (0.6): answers at 0.7
    assert t.decide("RARE", 0.7, "A title")[0] == "RARE" and t.decide("RARE", 0.7, None) == ("UNSURE", "unsure_threshold")       # untitled -> group U (0.99)
    assert t.decide("UNSURE", 1.0) == ("UNSURE", "unsure_model") and t.decide(None, 1.0)[1] == "unparsed" and t.decide("ADMISSION_SLIP", None)[1] == "no_confidence"
    assert K.Thresholds({"groups": {}, "counts": {}, "global_thr": 0.9}).decide("X", 0.95) == ("X", None)                         # unseen code -> global threshold


def test_label_conf_and_schema():
    r = reply("OPD_RECORD", 0.8); assert K.label_conf(r["text"], r["tok_lps"]) == pytest.approx(0.8)
    assert K.label_conf("{}", None) is None and K.label_conf("{}", [["x", -1.0, {}]]) is None
    schema, codes = K.schema_for(SYS); assert "UNSURE" in codes and "ADMISSION_SLIP" in codes and schema["properties"]["form_code"]["enum"] == codes


def fake_pages(tmp_path, n):
    c = TC.setup(tmp_path, n=n, max_usd=0); classify.run_route(c, router=TC.fake_router); return c


def attach(c, path="c10-live.yaml"):
    c.routing = RT.load(os.path.join(ROOT, path)); return c


def test_cascade_four_outcomes_and_pipeline_sees_only_fallbacks(tmp_path):
    c = attach(fake_pages(tmp_path, 4)); ids = sorted(C.page_ids(os.path.join(c.work, "routed", "pages")))
    ans = {ids[0]: reply("ADMISSION_SLIP", 0.99), ids[1]: reply("OPD_RECORD", 0.01), ids[2]: {"error": "RuntimeError"}, ids[3]: {"error": "TimeoutError"}}
    fm = FakeModal(ans); seen = []
    orig = classify._run_pipeline
    classify._run_pipeline = lambda ctx, C_, P, *a, **k: (seen.append(sorted(C_.page_ids(P.pages))), orig(ctx, C_, P, *a, **k))[1]
    try: info = classify.run_classify(c, c10=fm)
    finally: classify._run_pipeline = orig
    assert seen == [ids[1:]]                                                    # decided page never reaches the pipeline stages
    rows = {r["id"]: r for r in read_jsonl(c.pages_jsonl)}
    assert rows[ids[0]]["form_code"] == "ADMISSION_SLIP" and rows[ids[0]]["decided_by"] == "medgemma_c10" and rows[ids[0]]["backend_used"] == "medgemma_c10" and rows[ids[0]]["medgemma_conf"] == pytest.approx(0.99, abs=1e-5)
    assert rows[ids[1]]["backend_used"] == "pipeline" and rows[ids[1]]["fallback_reason"] == "unsure_threshold" and rows[ids[1]]["medgemma_code"] == "OPD_RECORD" and rows[ids[1]]["form_code"] is None
    assert rows[ids[2]]["fallback_reason"] == "backend_error:RuntimeError" and rows[ids[3]]["fallback_reason"] == "timeout"
    assert rows[ids[2]]["decided_by"] == "pending_model"                        # max_usd 0: the pipeline did not run, the page waits for it
    s = info["c10"]; assert s["pages"] == 4 and s["decided_by_medgemma"] == 1 and s["fell_back_to_pipeline"] == 3 and s["fallback_share"] == 0.75 and s["fallback_reasons"]["timeout"] == 1 and s["modal"]["gpu_s"] == 1.5
    assert sorted(os.listdir(os.path.join(c.work, "routed"))) == ["pages", "route.jsonl"] or os.path.isdir(os.path.join(c.work, "routed", "pages"))      # real pages dir restored
    assert len(C.page_ids(os.path.join(c.work, "routed", "pages"))) == 4 and not os.path.exists(os.path.join(c.work, "routed", "pages_all"))
    assert {r["id"]: r["form_code"] for r in C.read_jsonl(os.path.join(c.work, "final_labels.jsonl"))}[ids[0]] == "ADMISSION_SLIP"


def test_rerun_reuses_c10_answers_and_retries_errors(tmp_path):
    c = attach(fake_pages(tmp_path, 2)); ids = sorted(C.page_ids(os.path.join(c.work, "routed", "pages")))
    fm = FakeModal({ids[0]: reply("ADMISSION_SLIP", 0.99), ids[1]: {"error": "TimeoutError"}}); classify.run_classify(c, c10=fm)
    fm2 = FakeModal({ids[1]: reply("ADMISSION_SLIP", 0.99)}); classify.run_classify(c, c10=fm2)
    assert fm2.calls == [[ids[1]]]                                              # the answered page is not paid for twice; the timed-out one is retried
    assert {r["id"]: r["backend_used"] for r in read_jsonl(c.pages_jsonl)} == {ids[0]: "medgemma_c10", ids[1]: "medgemma_c10"}


def test_crash_leaves_pages_restorable(tmp_path):
    c = attach(fake_pages(tmp_path, 2)); P = C.Paths(c.work, c.hospital); ids = sorted(C.page_ids(P.pages))
    with pytest.raises(RuntimeError):
        with classify.pages_view(P, ids[:1]): raise RuntimeError("boom")
    assert len(C.page_ids(P.pages)) == 2 and not os.path.exists(P.pages + "_all")
    os.rename(P.pages, P.pages + "_all"); os.makedirs(P.pages)                  # simulated hard kill inside the view
    with classify.pages_view(P, ids): pass
    assert len(C.page_ids(P.pages)) == 2


def test_default_routing_is_untouched(tmp_path):
    c = fake_pages(tmp_path, 2); c.routing = RT.load()
    info = classify.run_classify(c, c10=FakeModal({}))
    assert "c10" not in info and all(r["backend_used"] is None for r in read_jsonl(c.pages_jsonl))


def test_modal_backend_batches_timeouts_and_refuses_foreign_app():
    with pytest.raises(ValueError): K.ModalC10("ft/26b-c10", SYS, app="vr-medgemma2")
    class RB:
        def __init__(s): s.sizes = []
        def remote(s, items, **kw):
            s.sizes.append(len(items))
            if any(i["id"] == "bad" for i in items): raise TimeoutError()
            return {"results": [dict(reply("OPD_RECORD", 0.9), id=i["id"]) for i in items], "wall_s": 3.0}
    class Rd:
        def __init__(s): s.run_batch = RB()
    rd = Rd(); m = K.ModalC10("ft/26b-c10", SYS, batch=2, concurrency=99, reader=rd, log=lambda *a: None); assert m.concurrency == 8      # never more than 8 GPUs
    out = m.classify([("a", b""), ("b", b""), ("bad", b""), ("c", b""), ("d", b"")])
    assert sorted(rd.run_batch.sizes) == [1, 2, 2] and out["bad"] == {"error": "TimeoutError"} and out["c"] == {"error": "TimeoutError"} and out["a"]["text"] and m.stats["failed_batches"] == 1 and m.stats["gpu_s"] == 6.0


def test_guard_read_still_refused_classify_c10_allowed_and_summary(tmp_path):
    yml = open(os.path.join(ROOT, "c10-live.yaml")).read()
    # classify c10 is the one allowed primary; its files are digested into the summary
    r = RT.load(os.path.join(ROOT, "c10-live.yaml")); assert r.c10_primary() and r.describe()["c10"]["thresholds_sha"] and r.version == "c10-live-1"
    # incomplete c10 block -> refused loudly
    bad = RT.Routing(__import__("yaml").safe_load(yml.replace("    thresholds: c10-thresholds-95.json # per-code confidence cuts fitted on the calib split (97% variant: c10-thresholds-97.json)\n", "")), source=os.path.join(ROOT, "x.yaml"))
    with pytest.raises(RT.RoutingError): bad.c10_primary()
    # read / extract / identity: a MedGemma primary is refused by the batch runner even with a complete c10 block
    for stage, backend in (("read", "medgemma_r:c10"), ("extract", "medgemma_r:c10")):
        d = __import__("yaml").safe_load(yml); d["stages"][stage] = {"chain": [backend, "sonnet"]}
        (tmp_path / "r.yaml").write_text(__import__("yaml").safe_dump(d))
        for f in ("c10-thresholds-95.json", "c10-system-prompt.txt"): (tmp_path / f).write_bytes(open(os.path.join(ROOT, f), "rb").read())
        inbox, mirror = TB.world(tmp_path / stage); calls = TB.Calls()
        rc, s = TB.go(tmp_path / stage, calls, inbox, mirror, extra=["--routing", str(tmp_path / "r.yaml")])
        assert rc == 1 and not calls and "primary path" in s["errors"][-1]["error"] and stage in s["errors"][-1]["error"]


def test_run_summary_fields(tmp_path):
    c = attach(fake_pages(tmp_path, 3)); ids = sorted(C.page_ids(os.path.join(c.work, "routed", "pages")))
    classify.run_classify(c, c10=FakeModal({ids[0]: reply("ADMISSION_SLIP", 0.99), ids[1]: reply("OPD_RECORD", 0.01), ids[2]: {"error": "TimeoutError"}}))
    b = B.backends_used(c); k = b["classify"]["c10"]
    assert k == {"pages": 3, "decided_by_medgemma": 1, "fell_back_to_pipeline": 2, "fallback_share": 0.6667, "fallback_reasons": {"unsure_threshold": 1, "timeout": 1}}
    assert b["classify"]["pages_by_backend"]["medgemma_c10"] == 1 and b["routing_digest"] == c.routing.digest and b["routing_version"] == "c10-live-1"
    assert b["classify"]["versions"] == {"medgemma_c": "c10"} and c.routing.describe()["c10"]["thresholds_sha"]
