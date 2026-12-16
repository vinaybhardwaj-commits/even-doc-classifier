"""Tests: single exclusion list + hard asserts in every builder, clean EHBR blind v2, real review-decision format, blank harvest, calibrated UNSURE, shadow off-by-default, reader harvest. No network / Modal / real data."""
import json, math, os, sys, tempfile, time
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "medgemma"))
from cycle import common as C, exclusion as XL, ehbr_blind_v2 as EB, harvest, build_cls_set, calibrate as CAL, shadow, harvest_reader, trigger
V = ["CONSENT_HOSPITALIZATION", "DISCHARGE_SUMMARY", "BLANK_OR_STRUCK_THROUGH", "UNSURE", "ADMISSION_SLIP"]
SHA = lambda n: ("%064x" % n)
def pid(n, p=0): return f"{SHA(n)}_{p:04d}"
def wj(path, rows):
    with open(path, "w") as f:
        for r in rows: f.write(json.dumps(r) + "\n")
def fake_rcr(blind_ehrc=(), blind_ehbr=(), kn=(), bench=(), holdout_files=()):
    t = tempfile.mkdtemp(); R = t + "/rcr"
    for d in ("medgemma/r4", "student/data", "kn100", "ocr_bakeoff", "bench"): os.makedirs(f"{R}/{d}")
    json.dump({"ehrc_key2": list(blind_ehrc) + [pid(9001)], "ehbr_key": list(blind_ehbr) + [pid(9002)]}, open(f"{R}/medgemma/r4/blind_keys_r5.json", "w"))
    json.dump({i: {} for i in kn}, open(f"{R}/kn100/reference.json", "w")); json.dump({"ids": [], "files": list(holdout_files), "have_ref": []}, open(f"{R}/medgemma/r4/holdout_kn.json", "w"))
    json.dump({"printed": list(bench)}, open(f"{R}/ocr_bakeoff/sample.json", "w")); json.dump({i: {} for i in bench}, open(f"{R}/bench/sample.json", "w")); open(f"{R}/key_ids.txt", "w").write("")
    wj(f"{R}/student/data/manifest.jsonl", []); os.makedirs(f"{R}/medgemma/exclusion", exist_ok=True); open(f"{R}/medgemma/exclusion/ehbr_blind_v2_pages.txt", "w").write(pid(9003) + "\n"); return R
def test_exclusion_list_has_every_source_page_and_file():
    R = fake_rcr([pid(1)], [pid(2)], [pid(3)], [pid(4)], [SHA(5)]); ex = XL.build(R)
    assert ex.hit(pid(1)) and ex.hit(pid(2)) and ex.hit(pid(3)) and ex.hit(pid(4))
    assert ex.hit(pid(1, 9)) and ex.hit(pid(5, 2))                 # another page of a blind file / a holdout file
    assert not ex.hit(pid(6)) and ex.meta["files"] == 8 and os.path.exists(f"{R}/medgemma/exclusion/exclusion_list.json")
    open(R + "/new.txt", "w").write(pid(7, 3) + "\n" + SHA(8) + "\n"); ex2 = XL.load(R, extra=[R + "/new.txt"])      # a new hospital's blind sample: page id and bare file sha
    assert ex2.hit(pid(7)) and ex2.hit(pid(8, 1)) and not XL.load(R).hit(pid(7))                                          # extras are per call, not written into the shared list
def test_assert_clean_hard_stop():
    R = fake_rcr([pid(1)]); ex = XL.load(R)
    assert XL.assert_clean([pid(2), pid(3)], ex)
    with pytest.raises(XL.LeakError): XL.assert_clean([pid(2), pid(1, 4)], ex)             # same file as a blind page
    with pytest.raises(XL.LeakError): XL.assert_clean([pid(2)], XL.Excl([], []))           # an empty list must never pass everything
def test_every_builder_loads_the_list_and_asserts():
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "medgemma")
    for f in ("build_r5.py", "build_r6.py", "build_r7.py", "build_train.py", "cycle/build_cls_set.py"):
        s = open(os.path.join(here, f)).read(); assert "exclusion as XL" in s and "XL.assert_clean(" in s and "XL.load(" in s, f
def test_cls_builder_raises_on_a_blind_file_page():
    R = fake_rcr([pid(900)]); t = [dict(id=pid(i), form_code="ADMISSION_SLIP", blank=False, title_text="t", trust="title_rule") for i in range(1, 30)]
    build_cls_set.build(t, vocab=V, rcr=R)
    with pytest.raises(AssertionError): build_cls_set.build(t + [dict(id=pid(900, 5), form_code="ADMISSION_SLIP", blank=False, title_text="t", trust="title_rule")], vocab=V, rcr=R)
def test_blank_pages_uncapped_and_upweighted():
    R = fake_rcr([pid(900)]); t = [dict(id=pid(i), form_code="ADMISSION_SLIP", blank=False, title_text="t", trust="title_rule") for i in range(1, 400)]
    t += [dict(id=pid(1000 + i), form_code="BLANK_OR_STRUCK_THROUGH", blank=True, title_text=None, trust="blank_vote") for i in range(40)]
    tr, va, S = build_cls_set.build(t, cap=20, k=0.0, vocab=V, rcr=R, val_files=0.01, blank_up=3)
    assert S["blank_unique"] >= 35 and S["blank_rows"] == 3 * S["blank_unique"] and sum(1 for r in tr + va if r["stratum"] == "ADMISSION_SLIP") == 20
def test_ehbr_blind_v2_is_clean_stratified_and_untitled_heavy():
    m = []; n = 0
    for f in range(400):
        for p in range(2):
            n += 1; m.append(dict(key=pid(f, p), sha=SHA(f), src="X", form_code=["CONSENT_HOSPITALIZATION", "DISCHARGE_SUMMARY", "ADMISSION_SLIP"][f % 3], family="F", decided_by="title_rule" if f % 5 else "panel_cheap"))
    trained = {pid(i, 0) for i in range(0, 100)}; R = fake_rcr([pid(300)]); ex = XL.load(R)
    got, S = EB.propose(m, trained, ex, n=60, untitled_frac=0.5, seed=1)
    ids = {d["key"] for d in got}; files = [d["sha"] for d in got]
    assert len(got) == 60 and len(set(files)) == 60                                       # one page per file
    assert not [i for i in ids if i in trained or XL.sha(i) in {XL.sha(t) for t in trained} or ex.hit(i)] and S["overlap_with_trained"] == 0 and S["overlap_with_exclusion"] == 0
    assert S["untitled"] >= 27 and S["form_codes"] == 3                                      # untitled over-sampled (title-rule pages are 80% of the pool)
    assert EB.alloc({"a": 100, "b": 4, "c": 0}, 10) == {"a": 6, "b": 4, "c": 0} or sum(EB.alloc({"a": 100, "b": 4, "c": 0}, 10).values()) == 10
def test_review_decisions_real_shape_and_blank_votes():
    d = tempfile.mkdtemp(); R = fake_rcr([pid(900)])
    wj(d + "/p.jsonl", [dict(id=pid(1), form_code="ADMISSION_SLIP", decided_by="title_rule", blank=False), dict(id=pid(2), form_code="ADMISSION_SLIP", decided_by="panel_cheap", agreement=1.0, blank=None)])
    os.makedirs(d + "/dec")
    wj(d + "/dec/a.jsonl", [dict(decision_id="1", ts="2026-12-01T00:00:00Z", user="u", hospital="EHBR", sha256=SHA(2), action="form", page=1, form_code="CONSENT_HOSPITALIZATION"),
                            dict(decision_id="2", ts="2026-12-02T00:00:00Z", user="u", hospital="EHBR", sha256=SHA(2), action="form", page=1, form_code="DISCHARGE_SUMMARY"),     # later wins
                            dict(decision_id="3", ts="2026-12-02T00:00:00Z", user="u", hospital="EHBR", sha256=SHA(3), action="form", page=3, form_code="BLANK_OR_STRUCK_THROUGH"),
                            dict(decision_id="4", ts="x", user="u", hospital="EHBR", sha256=SHA(4), action="link", individual_id="z")])                                              # not a form decision
    wj(d + "/b1.jsonl", [dict(id=pid(5), blank=True), dict(id=pid(6), blank=True), dict(id=pid(7), blank=False)]); wj(d + "/b2.jsonl", [dict(id=pid(5), blank=True, struck=False), dict(id=pid(6), blank=False), dict(id=pid(7), blank=False), dict(id=pid(900, 1), blank=True)])
    rows, S = harvest.harvest([d + "/p.jsonl"], [d + "/dec"], [], [], vocab=V, rcr=R, blank_run_files=[d + "/b1.jsonl", d + "/b2.jsonl"])
    assert rows[pid(2)]["form_code"] == "DISCHARGE_SUMMARY" and rows[pid(2)]["trust"] == "review" and S["review_overrode_pipeline"] == 1
    assert rows[pid(3, 2)]["blank"] is True and rows[pid(3, 2)]["form_code"] == "BLANK_OR_STRUCK_THROUGH"            # page is 1-based in the decision, 0-based in the id
    assert rows[pid(5)]["trust"] == "blank_vote" and rows[pid(5)]["blank"] is True and pid(6) not in rows and pid(7) not in rows and pid(900, 1) not in rows and pid(4) not in rows
    assert rows[pid(1)]["blank"] is False and S["blank_false"] == 1 and S["blank_true"] == 2
def test_label_conf_from_token_logprobs():
    toks = [['{"', -0.0, {}], ["form", -0.0, {}], ['_code', 0.0, {}], ['":"', 0.0, {}], ["ADM", math.log(0.9), {"ADM": math.log(0.9), "DIS": math.log(0.1)}], ["ISSION_SLIP", math.log(0.8), {}], ['","', 0.0, {}], ["blank", 0.0, {}], ['":', 0.0, {}], ["false", 0.0, {}], ["}", 0.0, {}]]
    text = "".join(t[0] for t in toks); r = CAL.label_conf(text, toks)
    assert r["label"] == "ADMISSION_SLIP" and abs(r["conf_seq"] - 0.72) < 1e-9 and abs(r["conf_first"] - 0.9) < 1e-9 and r["margin_first"] > 0
    assert CAL.label_conf("{}", [["{}", 0.0, {}]]) is None and CAL.label_conf("x", []) is None
def test_calibrated_unsure_thresholds_per_group_and_split():
    truth, pred = {}, {}
    for i in range(200):                       # group A: confidence separates right from wrong at 0.7; group B: model is always right
        a = i < 100; ok = (i % 10 != 0) if a else True; conf = (0.95 if ok else 0.4) if a else 0.9
        truth[pid(i)] = "ADMISSION_SLIP"; pred[pid(i)] = dict(id=pid(i), form_code=("ADMISSION_SLIP" if ok else "DISCHARGE_SUMMARY") if a else "CONSENT_HOSPITALIZATION", conf_seq=conf)
        if not a: truth[pid(i)] = "CONSENT_HOSPITALIZATION"
    G = lambda fc: {"ADMISSION_SLIP": "A", "DISCHARGE_SUMMARY": "A"}.get(fc, "B")
    th = CAL.fit_thresholds(pred, truth, G, target=0.99, min_cov=0.5, min_n=30)
    assert 0.4 < th["groups"]["A"] <= 0.95 and th["detail"]["A"]["accuracy"] >= 0.99 and th["groups"]["B"] <= 0.9
    out = CAL.apply(pred, th, G); wrong = [i for i in pred if pred[i]["form_code"] != truth[i]]
    assert all(out[i]["form_code"] == "UNSURE" for i in wrong) and sum(out[i]["form_code"] == "UNSURE" for i in out) == len(wrong)
    cal, test = CAL.split_by_file(list(pred)); assert not {XL.sha(i) for i in cal} & {XL.sha(i) for i in test} and len(cal) + len(test) == 200
    assert CAL.ece([(0.9, True)] * 9 + [(0.9, False)]) < 1e-9 and CAL.ece([(0.99, False)] * 10) > 0.9
    assert CAL.apply({"x": dict(form_code="ADMISSION_SLIP")}, th, G)["x"]["form_code"] == "ADMISSION_SLIP"          # no confidence -> no basis to abstain
def test_shadow_off_by_default_untitled_only_and_never_raises():
    calls = []; reader = lambda items: calls.append(len(items)) or [{"text": '{"form_code":"ADMISSION_SLIP","blank":false,"title_text":null}', "conf": 0.7} for _ in items]
    items = [dict(id=pid(i), jpeg=b"") for i in range(4)]; pipe = {pid(0): dict(form_code="DISCHARGE_SUMMARY", decided_by="title_rule"), **{pid(i): dict(form_code="DISCHARGE_SUMMARY", decided_by="panel_cheap") for i in (1, 2, 3)}}
    d = tempfile.mkdtemp(); up = []
    assert shadow.maybe_shadow("b1", items, pipe, reader, "r8", d, uploader=lambda l, u: up.append(u), env={}) is None and not calls and not up         # off by default
    r = shadow.maybe_shadow("b1", items, pipe, reader, "r8", d, uploader=lambda l, u: up.append(u), env={"MRD_SHADOW": "1"}, hospital="EHBR")
    assert calls == [3] and r["pages"] == 3 and r["disagreements"] == 3 and up == ["gs://clinical-infra-mrd-drive-mirror/pipeline/shadow/b1.jsonl"]
    rows = [json.loads(l) for l in open(d + "/b1.jsonl")]; assert len(rows) == 3 and rows[0]["model_conf"] == 0.7 and rows[0]["hospital"] == "EHBR" and "text" not in rows[0]
    def boom(l, u): raise OSError("net")
    assert shadow.maybe_shadow("b2", items, pipe, reader, "r8", d, uploader=boom, enable=True, log=lambda *_: None)["uri"] is None                    # upload failure is not a batch failure
    assert shadow.maybe_shadow("b3", items, pipe, lambda it: 1 / 0, "r8", d, enable=True, log=lambda *_: None)["error"] == "ZeroDivisionError"          # model failure neither
def test_trigger_reads_a_directory_of_batch_logs():
    d = tempfile.mkdtemp(); wj(d + "/a.jsonl", [dict(ts=1, answered=True, disagree=False)]); wj(d + "/b.jsonl", [dict(ts=2, answered=True, disagree=True)])
    assert len(trigger.shadow_rows(d)) == 2 and trigger.shadow_rows(d + "/none") == []
def test_reader_harvest_opus_only_and_excluded():
    d = tempfile.mkdtemp(); R = fake_rcr([pid(900)])
    wj(d + "/r.jsonl", [dict(id=pid(1), engine="opus-4-7", transcription="ಕನ್ನಡ text here", fields={"a": 1}), dict(id=pid(2), engine="sonnet-5-5", transcription="x"), dict(id=pid(3), model="claude-opus-5", transcription="plain english", adjudicated=True),
                        dict(id=pid(900, 2), engine="opus", transcription="blind file"), dict(id=pid(4), engine="opus", transcription="")])
    wj(d + "/c.jsonl", [dict(id=pid(3), transcription="corrected text"), dict(id=pid(5), fields={"k": "v"})])
    rows, S = harvest_reader.harvest_reader([d + "/r.jsonl"], [d + "/c.jsonl"], rcr=R)
    assert set(rows) == {pid(1), pid(3), pid(5)} and rows[pid(3)]["trust"] == "review_correction" and rows[pid(1)]["script"] == "bilingual" and S["rejected"]["excluded_blind_page_or_file"] == 1 and S["rejected"]["no_transcription"] == 1
    assert not any("transcription" in r or "text" in r for r in rows.values())
