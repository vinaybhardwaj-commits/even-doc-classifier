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
    def __call__(self, name, role=None):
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


def test_cheap_six_of_seven_agree():
    r = panel(all_models(gflash=reply("FACESHEET"))).classify_page(b"x")
    assert r["decided_by"] == "panel_cheap" and r["form_code"] == "MAR" and r["agreement"] == round(6 / 7, 3)


def test_cheap_four_agree_plus_three_unknown_is_not_cheap():  # refuter 1: invalid answers count against agreement
    a = all_models(gflash=reply("NOPE1"), kimi=reply("NOPE2"), qwen3vl=reply("NOPE3"))
    r = panel(a).classify_page(b"x")
    assert r["decided_by"] != "panel_cheap" and r["decided_by"] == "panel_full"  # 6 of 9 MAR with the Claude votes
    a = {m: reply("MAR") for m in CHEAP[:4]}; a.update({m: reply("NOPE") for m in CHEAP[4:]}); a.update(sonnet=reply("NURSING_NOTES"), opus=reply("FACESHEET"))
    assert panel(a).classify_page(b"x")["decided_by"] == "opus_adjudicator"  # 4 of 9 < 60%


def test_cheap_five_agree_two_error_is_not_cheap():
    a = all_models(gflash=RuntimeError("x"), kimi=RuntimeError("x"))
    assert panel(a).classify_page(b"x")["decided_by"] == "panel_full"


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
    assert r["decided_by"] == "panel_full" and r["form_code"] == "MAR" and r["agreement"] == round(6 / 9, 3)  # 4 valid cheap + 2 Claude
    assert st.calls.count("gflash") == 3
    assert len(by["gflash"]["attempt_log"]) == 3 and all("t" in x and x["status"] == "error" for x in by["gflash"]["attempt_log"])
    assert by["gflash"]["ts"] > 0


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
    rows = sorted(panel_eval.replay_cls(panel_eval.load_saved(d, CFG['models'])[0], kd, cfg, CAT))
    assert rows == [("panel_cheap", True), ("panel_full", False)]  # p2: 6 of 9 say MAR, key says FACESHEET
    # blank replay
    for m in BL:
        with open(os.path.join(d, f"{m}.jsonl"), "w") as f: f.write(json.dumps({"id": "p1", "blank": True, "struck": False}) + "\n")
    kb = {"p1": "BLANK_OR_STRUCK_THROUGH"}
    assert panel_eval.replay_blank(panel_eval.load_saved(d, CFG['models'])[1], kb, cfg, CAT) == [("panel_blank_vote", True)]


# ---- fix round 1
def test_blank_string_false_is_junk():  # refuter 4
    assert pd.parse_blank('{"blank": "false", "struck_through": false}')[0] == "junk"
    assert pd.parse_blank('{"blank": false, "struck_through": "false"}')[0] == "junk"
    assert pd.parse_blank('{"blank": 1}')[0] == "junk"
    assert pd.parse_blank('{"blank": false}') == ("ok", False)
    assert pd.parse_blank('{"blank": false, "struck_through": true}') == ("ok", True)
    a = {m: '{"blank": "false"}' for m in BL}
    r = blank_panel(a).is_blank(b"x"); assert r["blank"] is None and r["decided_by"] == "unresolved"


def test_retries_zero_still_tries_once_and_logs():  # refuter 5
    cfg = json.loads(json.dumps(CFG)); cfg["call"]["retries"] = 0
    st = Stub(all_models(gflash=RuntimeError("x"))); p = pd.Panel(cfg, caller_for=st, catalogue=CAT, sleep=lambda s: None); p._prompt = "P"
    r = p.classify_page(b"x"); by = {v["model"]: v for v in r["votes"]}
    assert by["gflash"]["status"] == "error" and st.calls.count("gflash") == 1 and len(by["gflash"]["attempt_log"]) == 1


def test_error_then_ok_and_ok_raw_kept():
    n = {"i": 0}
    def flaky(img, system, user):
        n["i"] += 1
        if n["i"] == 1: raise RuntimeError("503")
        return reply("MAR")
    r = panel(all_models(gflash=flaky)).classify_page(b"x"); v = {v["model"]: v for v in r["votes"]}["gflash"]
    assert v["status"] == "ok" and v["attempts"] == 2 and v["raw"] == reply("MAR")
    assert [x["status"] for x in v["attempt_log"]] == ["error", "ok"]


def test_junk_then_error_keeps_log():
    seq = iter(["junk", RuntimeError("x"), "junk"])
    def f(img, s, u):
        x = next(seq)
        if isinstance(x, Exception): raise x
        return x
    r = panel(all_models(gflash=f)).classify_page(b"x"); v = {v["model"]: v for v in r["votes"]}["gflash"]
    assert [x["status"] for x in v["attempt_log"]] == ["junk", "error", "junk"] and v["status"] == "junk"


def test_max_tokens_by_role():  # refuter 3: drive the real Bedrock caller with a fake boto3
    import types
    seen = []
    class RT:
        def converse(self, **kw):
            seen.append((kw["modelId"], kw["inferenceConfig"], kw["system"])); return {"output": {"message": {"content": [{"text": "{}"}]}}}
    boto3 = types.ModuleType("boto3"); boto3.Session = lambda **k: types.SimpleNamespace(client=lambda *a, **kw: RT())
    botocore = types.ModuleType("botocore"); bc = types.ModuleType("botocore.config"); bc.Config = lambda **k: None
    saved = {k: sys.modules.get(k) for k in ("boto3", "botocore", "botocore.config")}
    sys.modules.update(boto3=boto3, botocore=botocore, **{"botocore.config": bc})
    try:
        pd.make_caller("opus", CFG, "referee")(b"x", "S", "U")
        pd.make_caller("sonnet", CFG, "classify")(b"x", "S", "U")
        pd.make_caller("kimi", CFG, "classify")(b"x", "S", "U")
        pd.make_caller("kimi", CFG, "blank")(b"x", "S", "U")
        pd.make_caller("gemma3", CFG, "blank")(b"x", "S", "U")
        pd.make_caller("qwen3vl", CFG, "classify")(b"x", "S", "U")
    finally:
        for k, v in saved.items():
            if v is None: sys.modules.pop(k, None)
            else: sys.modules[k] = v
    toks = [c["maxTokens"] for _, c, _ in seen]
    assert toks == [500, 300, 400, 400, 120, 300]
    assert "temperature" not in seen[0][1] and seen[0][2][-1] == {"cachePoint": {"type": "default"}}
    assert seen[4][1]["temperature"] == 0 and len(seen[4][2]) == 1


def test_referee_and_votes_use_their_roles():
    roles = []
    class S2(Stub):
        def __call__(self, name, role=None):
            roles.append((name, role)); return super().__call__(name)
    a = {m: reply(c) for m, c in zip(CHEAP + ["sonnet"], ["MAR", "MAR", "MAR", "FACESHEET", "FACESHEET", "FACESHEET", "NURSING_NOTES", "MAR"])}
    a["opus"] = reply("MAR"); a["glite"] = reply("DISCHARGE_SUMMARY")
    p = pd.Panel(CFG, caller_for=S2(a), catalogue=CAT, sleep=lambda s: None); p._prompt = "P"; p.classify_page(b"x")
    assert ("opus", "referee") in roles and ("opus", "classify") in roles and ("gflash", "classify") in roles


def test_agreement_mode_matches_score_cls():  # refuter 2
    d = tempfile.mkdtemp(); names = ["gflash", "kimi", "qwen3vl", "gemma3", "opus"]
    key = {}
    for i in range(10): key[f"p{i}"] = "MAR"
    for n_i, m in enumerate(names):
        with open(os.path.join(d, f"cls_{m}.jsonl"), "w") as f:
            for i in range(10):
                # p0..p4: all agree and right; p5: 4/5 right; p6: 3/5 right; p7: 3/5 wrong top; p8: all wrong-but-different
                if i < 5: c = "MAR"
                elif i == 5: c = "MAR" if n_i < 4 else "FACESHEET"
                elif i == 6: c = "MAR" if n_i < 3 else "FACESHEET"
                elif i == 7: c = "FACESHEET" if n_i < 3 else "MAR"
                elif i == 8: c = "INVALID:x" + m
                else: c = "MAR"
                f.write(json.dumps({"id": f"p{i}", "form_code": c}) + "\n")
    cfg = json.loads(json.dumps(CFG))
    cls, blank = panel_eval.load_saved(d, CFG['models'])
    assert blank == {} and set(cls) == set(names)
    ns, table = panel_eval.agreement_table(cls, key, cfg, min_pages=10)
    # 100%: p0-4 + p9 = 6 pages, all right. 80%: + p5 = 7, all right. 60%: + p6, p7 = 9; p7 wrong -> 8 right. p8: share 0.2, never
    assert table == [(1.0, 6, 6, 10), (0.8, 7, 7, 10), (0.6, 9, 8, 10)]


def test_load_saved_detects_row_shapes_and_skips_errors():
    d = tempfile.mkdtemp()
    open(os.path.join(d, "cls_x.jsonl"), "w").write(json.dumps({"id": "a", "form_code": "MAR"}) + "\n" + json.dumps({"id": "b", "error": "e"}) + "\n")
    open(os.path.join(d, "y.jsonl"), "w").write(json.dumps({"id": "a", "blank": True, "struck": False}) + "\n")
    open(os.path.join(d, "kimi.jsonl"), "w").write(json.dumps({"id": "a", "form_code": "FACESHEET"}) + "\n")  # classification rows without the cls_ prefix
    cls, blank = panel_eval.load_saved(d, {"x": 1, "y": 1, "kimi": 1})
    assert set(cls) == {"x", "kimi"} and set(cls["x"]) == {"a"} and set(blank) == {"y"}


def test_title_map_shared_with_v3_tier():  # refuter 7
    import title_map, re
    d = tempfile.mkdtemp(); f = os.path.join(d, "c.csv")
    open(f, "w").write('form_code,title_variants\nA,"T ONE | t  two"\nB,\n')
    assert title_map.load_title_map(f) == {"T ONE": "A", "T TWO": "A"}
    assert pd.norm_title is title_map.norm and pd.load_title_map is title_map.load_title_map
    src = open(os.path.join(os.path.dirname(__file__), "..", "classifier", "v3_tier.py")).read()
    assert "from title_map import" in src and "load_title_map()" in src and "title_variants" not in src
    t2f, _, _ = pd.load_catalogue()
    assert t2f == title_map.load_title_map() and "FACESHEET" in t2f


def test_default_panel_lock_and_cfg_threshold_present():
    assert CFG["classify"]["cheap_min_valid"] == 6


def test_key_file_and_unknown_files_never_load_as_models():  # refuter round 2
    d = tempfile.mkdtemp(); keyf = os.path.join(d, "gold2_opus.jsonl")
    for i in ("p1", "p2"): open(keyf, "a").write(json.dumps({"id": i, "form_code": "MAR"}) + "\n")
    open(os.path.join(d, "cls_kimi.jsonl"), "w").write(json.dumps({"id": "p1", "form_code": "MAR"}) + "\n")
    open(os.path.join(d, "cls_opus.jsonl"), "w").write(json.dumps({"id": "p1", "form_code": "MAR"}) + "\n")
    open(os.path.join(d, "notes.jsonl"), "w").write(json.dumps({"id": "p1", "form_code": "MAR"}) + "\n")
    cls, _ = panel_eval.load_saved(d, CFG["models"], exclude=[keyf]); assert set(cls) == {"kimi", "opus"}
    # even a key that is named like a model is skipped when passed as exclude
    os.rename(keyf, os.path.join(d, "gemma3.jsonl"))
    cls, _ = panel_eval.load_saved(d, CFG["models"], exclude=[os.path.join(d, "gemma3.jsonl")]); assert "gemma3" not in cls


def test_key_map_and_new_codes_in_agreement_and_cli():
    assert panel_eval.parse_key_map("A=B,C=D") == {"A": "B", "C": "D"} and panel_eval.parse_key_map("") == {}
    assert panel_eval.parse_new_codes("N1, N2") == {"N1", "N2"}
    d = tempfile.mkdtemp()
    old = os.path.join(d, "old.csv"); open(old, "w").write("form_code,form_name\nMAR,x\nFACESHEET,y\n")
    assert panel_eval.parse_new_codes(old, {"MAR", "FACESHEET", "NEW_A"}) == {"NEW_A"}
    lst = os.path.join(d, "new.txt"); open(lst, "w").write("NEW_A\nNEW_B\n"); assert panel_eval.parse_new_codes(lst) == {"NEW_A", "NEW_B"}
    # 10 pages, 3 models; key says MAR except p0 (advice on discharge, key merged) and p1 (key could not name the new form)
    key = {f"p{i}": "MAR" for i in range(10)}; key["p0"] = "ADVICE_ON_DISCHARGE"; key["p1"] = "FACESHEET"
    for m in ("kimi", "opus", "sonnet"):
        with open(os.path.join(d, f"cls_{m}.jsonl"), "w") as f:
            for i in range(10):
                c = "DISCHARGE_SUMMARY" if i == 0 else "NEW_A" if i == 1 else "MAR"
                f.write(json.dumps({"id": f"p{i}", "form_code": c}) + "\n")
    kf = os.path.join(d, "gold2_opus.jsonl")
    with open(kf, "w") as f:
        for i, c in key.items(): f.write(json.dumps({"id": i, "form_code": c}) + "\n")
    cfg = json.loads(json.dumps(CFG)); cls, _ = panel_eval.load_saved(d, cfg["models"], exclude=[kf])
    k = panel_eval.load_key(kf, panel_eval.parse_key_map("ADVICE_ON_DISCHARGE=DISCHARGE_SUMMARY"))
    _, t = panel_eval.agreement_table(cls, k, cfg, min_pages=10)
    assert t[0] == (1.0, 10, 9, 10)  # p1 wrong without new-code acceptance
    _, t = panel_eval.agreement_table(cls, k, cfg, min_pages=10, new_codes={"NEW_A"})
    assert t[0] == (1.0, 10, 10, 10)
    # without the key map the merged page counts wrong
    k0 = panel_eval.load_key(kf, {}); _, t = panel_eval.agreement_table(cls, k0, cfg, min_pages=10, new_codes={"NEW_A"}); assert t[0][2] == 9
    # CLI end to end (default key map, new codes from a list), key file sits in the same dir
    import io, contextlib
    out = io.StringIO()
    with contextlib.redirect_stdout(out): panel_eval.main(["agreement", d, kf, "--accept-new-codes", "NEW_A", "--min-pages", "10"])
    assert "agreement over 3 models" in out.getvalue() and "100%" in out.getvalue()
