import json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "classifier"))
import panel_decide as pd, panel_eval

CFG = pd.load_config()
CFG["call"] = dict(CFG["call"], backoff_s=0, timeout_s=2)
CAT = ({"DISCHARGE SUMMARY": "DISCHARGE_SUMMARY", "FACESHEET": "FACESHEET", "EVEN HOSPITALS": "NOT_A_FORM_TITLE"},
       {"DISCHARGE_SUMMARY", "FACESHEET", "MAR", "NURSING_NOTES", "BLANK_OR_STRUCK_THROUGH"},
       {"DISCHARGE_SUMMARY": "DISCHARGE", "FACESHEET": "ADMIN_RECORD", "MAR": "MEDICATION", "NURSING_NOTES": "NURSING"})
CHEAP, EXTRA = CFG["classify"]["cheap_models"], CFG["classify"]["full_extra_models"]


def reply(code): return json.dumps({"form_code": code})


class Stub:
    """answers: model -> code | callable | Exception | raw string. Records calls."""
    def __init__(self, answers): self.answers, self.calls = answers, []
    def __call__(self, name):
        def call(img, system, user):
            self.calls.append(name); a = self.answers[name]
            if isinstance(a, Exception): raise a
            if callable(a): return a(img, system, user)
            return a if a.startswith("RAW:") is False else a[4:]
        return call


def panel(answers, **kw):
    p = pd.Panel(CFG, caller_for=Stub(answers), catalogue=CAT, sleep=lambda s: None, **kw)
    p._prompt = "CATALOGUE PROMPT\nReply with only this JSON"; return p


def all_models(**over):
    a = {m: reply("MAR") for m in CHEAP + EXTRA}; a.update(over); return a


# ---- classification
def test_title_rule_no_models():
    st = Stub({}); p = pd.Panel(CFG, caller_for=st, catalogue=CAT)
    r = p.classify_page(b"x", "  discharge   summary ")
    assert r["decided_by"] == "title_rule" and r["form_code"] == "DISCHARGE_SUMMARY" and r["l1_class"] == "DISCHARGE" and r["votes"] == [] and st.calls == []


def test_non_form_title_falls_through_to_models():
    r = panel(all_models()).classify_page(b"x", "EVEN HOSPITALS")
    assert r["decided_by"] == "panel_cheap"


def test_cheap_agree_skips_claude():
    st = Stub(all_models()); p = pd.Panel(CFG, caller_for=st, catalogue=CAT, sleep=lambda s: None); p._prompt = "P"
    r = p.classify_page(b"x")
    assert r["decided_by"] == "panel_cheap" and r["form_code"] == "MAR" and r["l1_class"] == "MEDICATION" and r["agreement"] == 1.0
    assert not set(st.calls) & set(EXTRA) and len(r["votes"]) == 7


def test_cheap_exactly_80pct_agrees_with_five_valid():
    # 4 of 5 valid answers agree = 0.8; two models error
    a = all_models(gflash=reply("FACESHEET"), kimi=RuntimeError("boom"), novapro=RuntimeError("boom"))
    r = panel(a).classify_page(b"x")
    assert r["decided_by"] == "panel_cheap" and r["form_code"] == "MAR" and r["agreement"] == 0.8


def test_full_agree_adds_claude():
    a = all_models(gflash=reply("FACESHEET"), kimi=reply("FACESHEET"), qwen3vl=reply("NURSING_NOTES"))  # cheap 4/7 MAR, not 80%
    st = Stub(a); p = pd.Panel(CFG, caller_for=st, catalogue=CAT, sleep=lambda s: None); p._prompt = "P"
    r = p.classify_page(b"x")
    assert r["decided_by"] == "panel_full" and r["form_code"] == "MAR" and len(r["votes"]) == 9
    assert r["agreement"] == round(6 / 9, 3) and {"sonnet", "opus"} <= set(st.calls)


def test_referee_blind_top_two():
    seen = {}
    def opus(img, system, user):
        if "candidate A" in user:
            seen["user"] = user; seen["system"] = system; return reply("FACESHEET")
        return reply("NURSING_NOTES")
    a = {m: reply(c) for m, c in zip(CHEAP + ["sonnet"], ["MAR", "MAR", "MAR", "FACESHEET", "FACESHEET", "FACESHEET", "NURSING_NOTES", "MAR"])}
    a["opus"] = opus; a["glite"] = reply("DISCHARGE_SUMMARY")
    r = panel(a).classify_page(b"x")
    assert r["decided_by"] == "opus_adjudicator" and r["form_code"] == "FACESHEET"
    ref = [v for v in r["votes"] if v.get("role") == "referee"][0]
    assert set(ref["candidates"]) == {"MAR", "FACESHEET"}
    assert "MAR" in seen["user"] and "FACESHEET" in seen["user"] and "sonnet" not in seen["user"].lower()
    assert "disagreed" in seen["system"]


def test_referee_failure_falls_back_to_plurality():
    def opus(img, system, user): raise RuntimeError("down") if "candidate" in user else None
    a = {m: reply(c) for m, c in zip(CHEAP + ["sonnet"], ["MAR", "MAR", "MAR", "FACESHEET", "FACESHEET", "FACESHEET", "NURSING_NOTES", "MAR"])}
    a["opus"] = opus; a["glite"] = reply("DISCHARGE_SUMMARY")
    r = panel(a).classify_page(b"x")
    assert r["decided_by"] == "panel_fallback" and r["form_code"] == "MAR"


def test_erroring_model_and_junk_are_recorded_not_counted():
    a = all_models(gflash=RuntimeError("503"), kimi="not json at all", gemma3=reply("MADE_UP_FORM"))
    st = Stub(a); p = pd.Panel(CFG, caller_for=st, catalogue=CAT, sleep=lambda s: None); p._prompt = "P"
    r = p.classify_page(b"x")
    by = {v["model"]: v for v in r["votes"]}
    assert by["gflash"]["status"] == "error" and by["gflash"]["attempts"] == 3
    assert by["kimi"]["status"] == "junk" and by["gemma3"]["status"] == "unknown_code" and by["gemma3"]["value"] == "MADE_UP_FORM"
    assert r["decided_by"] == "panel_cheap" and r["form_code"] == "MAR" and r["agreement"] == 1.0  # 4 valid, all MAR
    assert st.calls.count("gflash") == 3


def test_unknown_code_never_wins():
    a = {m: reply("INVENTED") for m in CHEAP}; a.update(sonnet=reply("MAR"), opus=reply("MAR"))
    r = panel(a).classify_page(b"x")
    assert r["form_code"] != "INVENTED" and r["decided_by"] in ("opus_adjudicator", "panel_fallback", "unresolved")


def test_too_few_valid_cheap_answers_escalates():
    a = all_models(); 
    for m in CHEAP[:4]: a[m] = RuntimeError("x")
    r = panel(a).classify_page(b"x")
    assert r["decided_by"] == "opus_adjudicator" and r["form_code"] == "MAR" and len(r["votes"]) == 10  # 5/9 < 60%, single candidate


def test_all_models_fail_is_unresolved():
    r = panel({m: RuntimeError("x") for m in CHEAP + EXTRA}).classify_page(b"x")
    assert r["decided_by"] == "unresolved" and r["form_code"] is None


def test_merge_applied_to_votes():
    cat = (CAT[0], CAT[1] | {"ADVICE_ON_DISCHARGE"}, CAT[2])
    a = {m: reply("ADVICE_ON_DISCHARGE") for m in CHEAP}
    p = pd.Panel(CFG, caller_for=Stub(a), catalogue=cat, sleep=lambda s: None); p._prompt = "P"
    assert p.classify_page(b"x")["form_code"] == "DISCHARGE_SUMMARY"


def test_timeout_counts_as_error():
    import time
    cfg = json.loads(json.dumps(CFG)); cfg["call"].update(timeout_s=0.05, retries=1)
    a = all_models(gflash=lambda *x: time.sleep(0.5) or reply("MAR"))
    p = pd.Panel(cfg, caller_for=Stub(a), catalogue=CAT, sleep=lambda s: None); p._prompt = "P"
    r = p.classify_page(b"x")
    assert {v["model"]: v for v in r["votes"]}["gflash"]["status"] == "error"


def test_audit_called_as_votes_complete():
    got = []; p = panel(all_models(), audit=got.append)
    r = p.classify_page(b"x")
    assert len(got) == 7 and [v["model"] for v in got] == [v["model"] for v in r["votes"]]


def test_config_changes_behaviour():
    cfg = json.loads(json.dumps(CFG)); cfg["classify"]["cheap_models"] = ["gflash", "kimi"]; cfg["classify"]["cheap_min_valid"] = 2
    st = Stub(all_models()); p = pd.Panel(cfg, caller_for=st, catalogue=CAT, sleep=lambda s: None); p._prompt = "P"
    r = p.classify_page(b"x")
    assert sorted(st.calls) == ["gflash", "kimi"] and r["decided_by"] == "panel_cheap"


def test_registry_matches_brief():
    m = CFG["models"]
    assert len(m) == 9 and all(m[k]["provider"] == "bedrock" and m[k]["region"] == "ap-south-1" for k in m if k not in ("gflash", "glite"))
    assert all(m[k]["provider"] == "vertex" and m[k]["region"] == "asia-south1" and m[k]["project"] == "clinical-infra" for k in ("gflash", "glite"))
    for k in ("sonnet", "opus"): assert m[k]["cache_point"] and m[k]["temperature"] is None
    for k in set(m) - {"sonnet", "opus"}: assert not m[k]["cache_point"] and m[k]["temperature"] == 0
    assert CFG["call"]["aws_profile"] == "bedrock" and CFG["call"]["session_name"] == "page-classifier"


# ---- blank
def blank_reply(b, s=False): return json.dumps({"blank": b, "struck_through": s})
BL = CFG["blank"]["vote_models"]
def blank_panel(answers, verdict="unsure"):
    return pd.Panel(CFG, caller_for=Stub(answers), catalogue=CAT, pixel_fn=lambda b: (verdict, 1.5), sleep=lambda s: None)


def test_blank_pixel_decides_without_models():
    st = Stub({}); p = pd.Panel(CFG, caller_for=st, catalogue=CAT, pixel_fn=lambda b: ("blank", 0.1))
    r = p.is_blank(b"x"); assert r["blank"] is True and r["decided_by"] == "pixel" and st.calls == []
    p.pixel_fn = lambda b: ("filled", 9.0); assert p.is_blank(b"x")["blank"] is False


def test_blank_vote_four_of_seven():
    a = {m: blank_reply(i < 4) for i, m in enumerate(BL)}
    r = blank_panel(a).is_blank(b"x"); assert r["blank"] is True and r["decided_by"] == "panel_blank_vote" and r["blank_votes"] == 4
    a = {m: blank_reply(i < 3) for i, m in enumerate(BL)}
    assert blank_panel(a).is_blank(b"x")["blank"] is False


def test_blank_struck_counts_and_claude_excluded():
    a = {m: blank_reply(False, i < 4) for i, m in enumerate(BL)}; a.update(sonnet=blank_reply(True), opus=blank_reply(True))
    st = Stub(a); p = pd.Panel(CFG, caller_for=st, catalogue=CAT, pixel_fn=lambda b: ("unsure", 2), sleep=lambda s: None)
    r = p.is_blank(b"x"); assert r["blank"] is True and not {"sonnet", "opus"} & set(st.calls)


def test_blank_errors_and_junk():
    a = {m: blank_reply(True) for m in BL}; a["gflash"] = RuntimeError("x"); a["kimi"] = "garbage"; a["glite"] = '{"nope": 1}'
    r = blank_panel(a).is_blank(b"x")
    assert r["blank"] is True and r["blank_votes"] == 4  # 4 valid answers, all blank
    assert {v["status"] for v in r["votes"]} == {"ok", "error", "junk"}
    a = {m: RuntimeError("x") for m in BL}
    r = blank_panel(a).is_blank(b"x"); assert r["blank"] is None and r["decided_by"] == "unresolved"


# ---- replay
def test_panel_eval_replay():
    d = tempfile.mkdtemp(); key = os.path.join(d, "key.jsonl")
    with open(key, "w") as f:
        for i, c in (("p1", "MAR"), ("p2", "FACESHEET")): f.write(json.dumps({"id": i, "form_code": c}) + "\n")
    for m in CHEAP + EXTRA:
        with open(os.path.join(d, f"cls_{m}.jsonl"), "w") as f:
            f.write(json.dumps({"id": "p1", "form_code": "MAR"}) + "\n")
            f.write(json.dumps({"id": "p2", "form_code": "MAR" if m in ("gflash", "kimi", "qwen3vl", "opus", "sonnet", "gemma3") else "FACESHEET"}) + "\n")
    cfg = json.loads(json.dumps(CFG)); cfg["call"]["retries"] = 1
    kd = {r["id"]: r["form_code"] for r in map(json.loads, open(key))}
    rows = sorted(panel_eval.replay_cls(panel_eval.load_saved(d, "cls_"), kd, cfg, CAT))
    assert rows == [("panel_cheap", True), ("panel_full", False)]  # p2: 6 of 9 say MAR, key says FACESHEET
    # blank replay
    for m in BL:
        with open(os.path.join(d, f"{m}.jsonl"), "w") as f: f.write(json.dumps({"id": "p1", "blank": True, "struck": False}) + "\n")
    kb = {"p1": "BLANK_OR_STRUCK_THROUGH"}
    assert panel_eval.replay_blank(panel_eval.load_saved(d, ""), kb, cfg, CAT) == [("panel_blank_vote", True)]
