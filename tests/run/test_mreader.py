"""MedGemma reader as the primary READ backend (fake Modal + fake Opus): confident / unsure / runaway / error / timeout -> Opus fallback; cap and order; invalid Opus output; image-only Opus request; default untouched; no Sonnet."""
import json, math, os, sys
import pytest, yaml
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import mreader as M, routing as RT, read_stage
from classifier.run.config import Ctx, read_jsonl
from PIL import Image

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "routing")
SHA = lambda n: f"{n:064x}"
LIVE = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); LA = LIVE["medgemma"]["read"]["adapter"]; LCT = LIVE["medgemma"]["classify"]["thresholds"]       # the adapters the live routing names today
THR = {"adapter": "readerA", "metric": "exp_mean_logprob", "target": 0.95, "types": {"printed_filled": 0.8, "handwritten": 0.6, "kannada": 0.7}, "default": 0.7}


def thr(**kw): return M.ReadThresholds({**THR, **kw}, "t")
def res(conf=0.95, text="some page text\nline two", **kw): return {"text": text, "conf": conf, "finish": "stop", "runaway": None, "out_tok": 10, **kw}


class FakeModal:
    key = "ft/26b-readerA"
    def __init__(self, answers): self.answers, self.stats, self.calls = answers, {"batches": 1, "failed_batches": 0, "gpu_s": 1.0, "wall_s": 2.0}, []
    def read(self, items): self.calls.append([i for i, _ in items]); return {i: self.answers[i] for i, _ in items}


class FakeOpus:
    def __init__(self, answers=None, default=None): self.answers, self.default, self.calls = answers or {}, default, []
    def read(self, items):
        self.calls.append([i for i, _ in items]); out = {}
        for i, jpg in items:
            assert isinstance(jpg, bytes)
            out[i] = self.answers.get(i) or self.default or {"text": f"opus text {i[-3:]}", "in_tok": 2000, "out_tok": 500, "usd": 0.02}
        return out


def png(path, n=0):
    Image.new("RGB", (40 + n, 30), (255, 255, 255)).save(path)
    return path


def imgs(tmp_path, n): return {f"p{i:03d}": png(str(tmp_path / f"p{i:03d}.png"), i) for i in range(n)}


# ---- confidence, thresholds, page types
def test_page_conf_and_thresholds(tmp_path):
    assert M.page_conf([["a", math.log(0.5), {}], ["b", math.log(0.5), {}]]) == pytest.approx(0.5) and M.page_conf([]) is None and M.page_conf([["a", None, {}]]) is None
    t = thr(); assert t.threshold("handwritten") == 0.6 and t.threshold("tables") == 0.7        # type missing from the file -> default
    p = tmp_path / "t.json"; p.write_text(json.dumps(THR))
    assert M.ReadThresholds.load(str(p), "readerA").digest and pytest.raises(ValueError, M.ReadThresholds.load, str(p), "readerB")          # fitted for another reader -> refused
    with pytest.raises(ValueError): thr(types={"nonsense": 0.5})
    with pytest.raises(ValueError): thr(metric="mean_prob")


def test_page_type_of():
    assert M.page_type_of("DISCHARGE_SUMMARY", "plain printed text") == "printed_filled" and M.page_type_of("DISCHARGE_SUMMARY", "ಕನ್ನಡ ಪಠ್ಯ ಇಲ್ಲಿದೆ ok") == "kannada"
    assert M.page_type_of("HANDWRITTEN_NOTE_UNTITLED", "x") == "handwritten" and M.page_type_of("LAB_REPORT", "x") == "outside_reports"
    assert M.page_type_of("DISCHARGE_SUMMARY", "\n".join("a | b | c" for _ in range(8))) == "tables" and M.page_type_of("X", "t", hint="poor_scans") == "poor_scans" and M.page_type_of("X", "t", hint="bogus") != "bogus"


@pytest.mark.parametrize("r,why", [(res(0.95), None), (res(0.2), "below_threshold"), (res(0.95, runaway="tail_loop"), "runaway:tail_loop"), ({"error": "RuntimeError"}, "backend_error:RuntimeError"),
                                    ({"error": "TimeoutError"}, "timeout"), (res(0.95, text="  \n"), "empty"), (res(None), "no_confidence")])
def test_unsure_reason(r, why): assert M.unsure_reason(r, r.get("conf"), "printed_filled", thr()) == why


# ---- cascade: five outcomes -> fallback; cap and order
def test_cascade_outcomes_and_fallback(tmp_path):
    pages = imgs(tmp_path, 40); ans = {i: res(0.97) for i in pages}
    ans["p000"], ans["p001"], ans["p002"], ans["p003"], ans["p004"] = res(0.1), res(0.97, runaway="repeat_lines"), {"error": "RuntimeError"}, {"error": "TimeoutError"}, res(0.97, text="")
    rows = M.read_cascade(pages, FakeModal(ans), thr()); assert rows["p010"]["read_backend"] == "medgemma_r" and rows["p010"]["decided_by"] == "medgemma_r" and rows["p010"]["read_fallback_reason"] is None
    assert [rows[f"p00{k}"]["read_fallback_reason"] for k in range(5)] == ["below_threshold", "runaway:repeat_lines", "backend_error:RuntimeError", "timeout", "empty"]
    opus = FakeOpus(); rows = M.apply_opus(rows, pages, opus, 0.05)          # floor(0.05 * 40) = 2 Opus pages; the 5 unsure ones compete
    assert len(opus.calls[0]) == 2 and sum(r["read_backend"] == "opus" for r in rows.values()) == 2
    assert set(opus.calls[0]) == {"p002", "p003"}                                # error / timeout (margin -1, no usable page) come before empty / runaway / low confidence
    o = rows["p002"]; assert o["decided_by"] == "opus" and o["text"].startswith("opus text") and o["opus_usd"] == 0.02 and o["medgemma_conf"] is None
    k = rows["p000"]; assert k["read_backend"] == "medgemma_r_lowconf" and k["read_lowconf"] and k["text"] == "some page text\nline two" and k["read_fallback_reason"] == "below_threshold>opus_cap" and k["decided_by"] == "medgemma_r_lowconf"
    r = rows["p001"]; assert r["read_backend"] == "medgemma_r_lowconf" and r["text"]            # runaway page keeps MedGemma's (guard-trimmed) text, flagged
    e = rows["p004"]; assert e["read_backend"] == "pending" and e["text"] == "" and e["read_lowconf"] and e["read_fallback_reason"].endswith("opus_cap")      # empty + past the cap: pending, never a silent empty read
    s = M.summarize(rows, None, thr()); assert s["opus_share"] == 0.05 and s["pending"] == 1 and s["lowconf_kept"] == 2 and s["by_backend"]["medgemma_r"] == 35 and s["by_page_type"]["printed_filled"]["opus"] == 2


def test_cap_orders_lowest_margin_first_and_never_exceeds_5_percent(tmp_path):
    pages = imgs(tmp_path, 40); ans = {i: res(0.99) for i in pages}; ans["p005"], ans["p006"], ans["p007"] = res(0.50), res(0.10), res(0.30)      # all below 0.8
    opus = FakeOpus(); rows = M.apply_opus(M.read_cascade(pages, FakeModal(ans), thr()), pages, opus, 0.05)
    assert opus.calls == [["p006", "p007"]] and rows["p005"]["read_backend"] == "medgemma_r_lowconf"          # lowest confidence first, two pages = floor(5% of 40)
    opus2 = FakeOpus(); M.apply_opus(M.read_cascade(imgs(tmp_path, 10), FakeModal({f"p{i:03d}": res(0.1) for i in range(10)}), thr()), imgs(tmp_path, 10), opus2, 0.05); assert opus2.calls == []      # floor(0.5) = 0


def test_invalid_opus_output_is_unsure(tmp_path):
    pages = imgs(tmp_path, 60); ans = {i: res(0.99) for i in pages}; ans["p001"], ans["p002"], ans["p003"] = res(0.1), res(0.11), res(0.12)
    cases = {"p001": {"text": "   ", "usd": 0.01}, "p002": {"error": "ThrottlingException"}, "p003": {"text": "fine", "fields": "not a dict"}}
    rows = M.apply_opus(M.read_cascade(pages, FakeModal(ans), thr()), pages, FakeOpus(answers=cases), 0.05)       # cap = 3 pages, all three tried
    assert [rows[k]["read_fallback_reason"] for k in ("p001", "p002", "p003")] == ["below_threshold>opus_unsure"] * 1 + ["below_threshold>opus_error:ThrottlingException", "below_threshold>opus_unsure"]
    assert all(rows[k]["read_backend"] == "medgemma_r_lowconf" and rows[k]["text"] and rows[k]["opus_usd"] == 0 for k in cases)
    assert M.opus_ok({"text": "x"}) and not M.opus_ok({"text": ""}) and not M.opus_ok(None) and not M.opus_ok({"error": "x", "text": "t"}) and M.opus_ok({"text": "t", "fields": {"a": 1}})


def test_opus_request_is_image_only_and_fields_must_parse():
    req = M.build_opus_request(b"JPEG"); blocks = req["messages"][0]["content"]
    assert [list(b) for b in blocks] == [["image"], ["text"]] and blocks[0]["image"]["source"]["bytes"] == b"JPEG" and blocks[1]["text"] == M.USER_TEXT and req["modelId"].endswith("opus-5-5") and "sonnet" not in req["modelId"].lower()
    calls = []
    class Client:
        def __init__(self, replies): self.replies = list(replies)
        def converse(self, **kw): calls.append(kw); return {"output": {"message": {"content": [{"text": self.replies.pop(0)}]}}, "usage": {"inputTokens": 1000, "outputTokens": 200}}
    o = M.OpusRead(client=Client(["page text", '{"uhid": "1"}']), fields_prompt="FIELDS PROMPT"); i, r = o._one(("a", b"J"))
    assert r["text"] == "page text" and r["fields"] == {"uhid": "1"} and r["usd"] == pytest.approx((2000 * 5 + 400 * 25) / 1e6) and len(calls) == 2
    for c in calls:      # nothing but the system prompt and the image + fixed user text: no MedGemma / pipeline text can be in the request
        assert [list(b) for b in c["messages"][0]["content"]] == [["image"], ["text"]] and c["messages"][0]["content"][1]["text"] == M.USER_TEXT
    o = M.OpusRead(client=Client(["page text", "not json"]), fields_prompt="F"); assert o._one(("a", b"J"))[1] == {"error": "fields_unparsed"}
    gated = M.OpusRead(client=Client(["t"]), before_call=lambda: (_ for _ in ()).throw(RuntimeError("Capped"))); assert gated._one(("a", b"J"))[1] == {"error": "RuntimeError"}


def test_modal_reader_batches_timeouts_and_runaway(tmp_path):
    class RB:
        def __init__(s): s.sizes = []
        def remote(s, items, **kw):
            assert "runaway_guard" not in kw and kw["logprobs"] == 1 and kw["loop_guard"] is True and all(it["jpegs"] and it["system"] for it in items); s.sizes.append(len(items))
            if any(it["id"] == "bad" for it in items): raise TimeoutError()
            return {"wall_s": 3.0, "results": [{"id": it["id"], "text": "line\n" * 40 if it["id"] == "loop" else ("".join(f"distinct line number {n} of a long page\n" for n in range(200)) if it["id"] == "long" else "ok text"), "finish": "stop", "out_tok": 5, "tok_lps": [["a", math.log(0.9), {}]] * 3} for it in items]}
    class Rd: run_batch = RB()
    m = M.ModalReader("ft/26b-readerA", reader=Rd(), batch=2, concurrency=2, log=lambda *a: None); out = m.read([(k, b"j") for k in ("a", "loop", "bad", "c")]); assert m.read([("long", b"j")])["long"]["runaway"] is None      # a long legitimate page is not 'too_long' without a real expected length
    assert M.ModalReader("k", reader=Rd(), expected_chars=1000, log=lambda *a: None).read([("long", b"j")])["long"]["runaway"] == "too_long"
    assert out["a"]["conf"] == pytest.approx(0.9) and out["a"]["runaway"] is None and out["loop"]["runaway"] == "repeat_lines" and out["bad"] == {"error": "TimeoutError"} and out["c"] == {"error": "TimeoutError"}
    with pytest.raises(ValueError): M.ModalReader("k", app="some-other-app")           # shared Modal workspace: mrd-* only
    assert M.ModalReader("k", concurrency=50).concurrency == 8


def test_runaway_text_is_trimmed_not_kept_whole():
    loop = "page head\n" + "BP 120/80 mmHg\n" * 400; row = M.to_row("p", res(0.99, text=loop, runaway="repeat_lines"), thr())
    assert row["read_fallback_reason"] == "runaway:repeat_lines" and 0 < len(row["text"]) < len(loop) / 10 and row["text"].startswith("page head")


def test_rerun_uses_cache_and_retries_errors(tmp_path):
    pages = imgs(tmp_path, 3); cache = str(tmp_path / "c.jsonl"); fm = FakeModal({"p000": res(0.99), "p001": {"error": "RuntimeError"}, "p002": res(0.99)})
    M.read_cascade(pages, fm, thr(), cache_path=cache); fm2 = FakeModal({"p001": res(0.99)}); rows = M.read_cascade(pages, fm2, thr(), cache_path=cache)
    assert fm2.calls == [["p001"]] and rows["p001"]["read_backend"] == "medgemma_r"


# ---- routing: mrd-live.yaml, guard, no Sonnet, default untouched
def test_mrd_live_routing_and_one_line_swap():
    r = RT.load(os.path.join(ROOT, "mrd-live.yaml")); assert r.version == "mrd-live-2" and r.c10_primary() and r.read_primary()
    c = r.read_cfg(); assert c["adapter"] == LA and c["key"] == f"ft/26b-{LA}" and c["thresholds"] == f"mrd-read-thresholds-{LA}.json" and os.path.isfile(r.read_files()) and r.chain("read") == ["medgemma_r:live", "opus"]
    d = r.describe(); assert d["mread"]["adapter"] == LA and d["mread"]["thresholds_sha"] and d["c10"]["thresholds_sha"]
    y = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); y["medgemma"]["read"]["adapter"] = "readerB"; b = RT.Routing(y, source=os.path.join(ROOT, "mrd-live.yaml"))
    assert b.read_primary() and b.read_cfg()["key"] == "ft/26b-readerB" and b.read_cfg()["thresholds"] == "mrd-read-thresholds-readerB.json"           # the one line


def test_no_sonnet_anywhere_in_mrd_live():
    y = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); names = []
    for st in ("classify", "read", "extract", "identity"):
        sc = y["stages"][st]; names += list(sc.get("chain") or []) + list(sc.get("shadow") or []) + [b for v in (sc.get("page_types") or {}).values() for b in v]
    assert names and not any("sonnet" in str(n).lower() for n in names) and "sonnet" not in json.dumps(y["medgemma"]).lower() and "sonnet" not in open(os.path.join(ROOT, "mrd-live.yaml")).read().lower().replace("no sonnet", "").replace("sonnet removed", "")
    for st, chain in (("read", ["medgemma_r:live", "sonnet"]), ("classify", ["medgemma_c:c10", "sonnet"])):
        z = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); z["stages"][st]["chain"] = chain
        with pytest.raises(RT.RoutingError, match="Sonnet"): RT.Routing(z, source=os.path.join(ROOT, "mrd-live.yaml")).read_primary()
    z = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); z["stages"]["read"]["page_types"] = {"handwritten": ["sonnet"]}
    with pytest.raises(RT.RoutingError): RT.Routing(z, source="x").read_primary()
    for mut in (lambda z: z["medgemma"]["read"].pop("adapter"), lambda z: z["medgemma"]["read"].update(max_fallback_share=0.2), lambda z: z["medgemma"]["read"].update(app="shared-app"), lambda z: z["medgemma"].update(enabled=False),
                lambda z: z["stages"]["read"].update(chain=["opus", "medgemma_r:live"])):
        z = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); mut(z)
        with pytest.raises(RT.RoutingError): RT.Routing(z, source=os.path.join(ROOT, "mrd-live.yaml")).read_primary()


def test_default_behaviour_untouched():
    d = RT.load(); assert not d.read_primary() and not d.c10_primary() and d.is_default_chain("read") and d.describe()["mread"] is None
    c = RT.load(os.path.join(ROOT, "c10-live.yaml")); assert not c.read_primary()                              # c10-live: read stays Opus-only
    y = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); del y["medgemma"]["read"]; h = RT.Routing(y, source="x")
    assert not h.read_primary() and h.primary_uses_medgemma("read")           # a MedGemma read chain without the reader block stays refused by the batch guard (no adapter, no thresholds)


# ---- read stage, end to end with fakes
def stage_ctx(tmp_path, n=40, readers=(), max_usd=0.0, thresholds=None):
    pages = []; paths = imgs(tmp_path, n)
    for i, p in enumerate(sorted(paths)):
        pages.append({"id": f"{SHA(i + 1)}_0000", "sha256": SHA(i + 1), "page": 0, "path": paths[p], "form_code": "DISCHARGE_SUMMARY", "blank": False, "vendor": "v"})
    ctx = Ctx(out=str(tmp_path / "o"), hospital="EHRC", log=lambda *a: None, readers=list(readers), max_usd=max_usd)
    os.makedirs(os.path.dirname(ctx.pages_jsonl), exist_ok=True); open(ctx.pages_jsonl, "w").write("".join(json.dumps(p) + "\n" for p in pages))
    y = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); (tmp_path / f"mrd-read-thresholds-{LA}.json").write_text(json.dumps(thresholds or {**THR, "adapter": LA})); (tmp_path / "r.yaml").write_text(yaml.safe_dump(y))
    ctx.routing = RT.load(str(tmp_path / "r.yaml")); return ctx, pages


def test_read_stage_outputs_summary_and_no_bedrock(tmp_path):
    ctx, pages = stage_ctx(tmp_path, readers=["bedrock"], max_usd=5.0); ids = [p["id"] for p in pages]
    ans = {i: res(0.97) for i in ids}; ans[ids[3]] = res(0.2); ans[ids[4]] = {"error": "TimeoutError"}; ans[ids[5]] = res(0.3); ans[ids[6]] = res(0.97, runaway="tail_loop")
    fm, fo = FakeModal(ans), FakeOpus()

    def boom(*a, **k): raise AssertionError("the Sonnet bedrock reader must not run with the MedGemma reader routing")
    s = read_stage.run(ctx, runner_factory=boom, mreader=fm, opus=fo)
    recs = {r["id"]: r for r in read_jsonl(ctx.read_out) if r["kind"] == "read"}; assert len(recs) == 40 and s["pages_pending"] == 0
    a = recs[ids[0]]; assert (a["read_backend"], a["decided_by"], a["medgemma_conf"], a["read_fallback_reason"], a["page_type"], a["engine"]) == ("medgemma_r", "medgemma_r", 0.97, None, "printed_filled", f"medgemma:{LA}")
    assert len(fo.calls[0]) == 2 and {recs[i]["read_backend"] for i in fo.calls[0]} == {"opus"} and recs[ids[4]]["decided_by"] == "opus" and recs[ids[4]]["cost_usd"] == 0.02 and recs[ids[4]]["engine"] == "opus"
    low = [r for r in recs.values() if r["read_backend"] == "medgemma_r_lowconf"]; assert len(low) == 2 and all(r["flags"]["read_lowconf"] and r["text"] for r in low)
    m = s["medgemma_reader"]; assert m["pages"] == 40 and m["opus_share"] == 0.05 and m["routing_version"] == "mrd-live-2" and m["routing_digest"] == ctx.routing.digest and m["by_backend"] == {"medgemma_r": 36, "opus": 2, "medgemma_r_lowconf": 2}
    assert m["by_page_type"]["printed_filled"]["opus"] == 2 and s["readers"]["bedrock"]["status"].startswith("refused") and s["pages_by_reader"] == {"medgemma_r": 40} and s["medgemma_reader"]["pages_in_output"]["opus"] == 2
    assert not [r for r in read_jsonl(ctx.read_out) if r["kind"] == "extract"]           # text-only reader: no empty extract is invented
    n = len(fm.calls); read_stage.run(ctx, mreader=fm, opus=fo); assert len(fm.calls) == n and len(read_jsonl(ctx.read_out)) == len(recs)       # rerun: nothing read twice (append-only output)


def test_read_stage_without_budget_keeps_medgemma_text_and_pending_has_reason(tmp_path):
    ctx, pages = stage_ctx(tmp_path); ids = [p["id"] for p in pages]; ans = {i: res(0.97) for i in ids}; ans[ids[0]] = res(0.1); ans[ids[1]] = {"error": "RuntimeError"}
    s = read_stage.run(ctx, mreader=FakeModal(ans))          # real OpusRead, max_usd 0: the gate refuses every paid call before any client is made
    recs = {r["id"]: r for r in read_jsonl(ctx.read_out) if r["kind"] == "read"}; assert recs[ids[0]]["read_backend"] == "medgemma_r_lowconf" and recs[ids[0]]["flags"]["read_lowconf"]
    pend = read_jsonl(ctx.read_pending); assert [p["id"] for p in pend] == [ids[1]] and pend[0]["reason"].startswith("medgemma_backend_error") and s["pages_pending"] == 1


def test_read_stage_default_routing_unchanged(tmp_path):
    ctx, pages = stage_ctx(tmp_path, n=3); ctx.routing = RT.load()           # default routing: the MedGemma pass never runs
    def boom(*a, **k): raise AssertionError
    s = read_stage.run(ctx, mreader=type("X", (), {"read": boom})()); assert "medgemma_reader" not in s and s["pages_pending"] == 3 and s["pages_covered"] == 0


def test_batch_guard_lifted_only_for_named_reader(tmp_path):
    from . import test_batch as TB
    yml = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml")))
    for f in (LCT, "c10-system-prompt.txt"): (tmp_path / f).write_bytes(open(os.path.join(ROOT, f), "rb").read())
    def attempt(name, y, thresholds_file):
        d = tmp_path / name; d.mkdir(); (d / "r.yaml").write_text(yaml.safe_dump(y))
        for f in (LCT, "c10-system-prompt.txt"): (d / f).write_bytes((tmp_path / f).read_bytes())
        if thresholds_file: (d / f"mrd-read-thresholds-{LA}.json").write_text(json.dumps({**THR, "adapter": LA}))
        inbox, mirror = TB.world(d); calls = TB.Calls(); rc, s = TB.go(d, calls, inbox, mirror, extra=["--routing", str(d / "r.yaml")]); return rc, s, calls
    rc, s, calls = attempt("nothr", yml, False)             # reader named, thresholds file missing: refused, and with its own message (the guard did not say 'primary path')
    assert rc == 1 and f"mrd-read-thresholds-{LA}.json is missing" in s["errors"][-1]["error"] and not calls
    y2 = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); del y2["medgemma"]["read"]            # chain names MedGemma, no reader block: the old guard refuses
    rc, s, calls = attempt("noblock", y2, True); assert rc == 1 and "primary path" in s["errors"][-1]["error"] and "read" in s["errors"][-1]["error"] and not calls
    y3 = yaml.safe_load(open(os.path.join(ROOT, "mrd-live.yaml"))); y3["stages"]["extract"] = {"chain": ["medgemma_r:live", "opus"]}         # extract MedGemma primary stays refused
    rc, s, calls = attempt("extract", y3, True); assert rc == 1 and "extract" in s["errors"][-1]["error"] and "primary path" in s["errors"][-1]["error"]
