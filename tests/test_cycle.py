"""Tests for medgemma/cycle (shadow log, harvester, classifier set, scorecard gate, trigger). No network, no Modal, no real data."""
import json, os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "medgemma"))
from cycle import common as C, shadow, harvest, build_cls_set, scorecard, trigger
V = ["CONSENT_HOSPITALIZATION", "DISCHARGE_SUMMARY", "BLANK_OR_STRUCK_THROUGH", "UNSURE", "ADMISSION_SLIP"]
SHA = lambda n: ("%064x" % n)
def pid(n, p=0): return f"{SHA(n)}_{p:04d}"
def wj(path, rows):
    with open(path, "w") as f:
        for r in rows: f.write(json.dumps(r) + "\n")
def test_parse_cls_rejects_out_of_vocab():
    assert C.parse_cls('{"form_code":"DISCHARGE_SUMMARY","blank":false,"title_text":null}', V)["form_code"] == "DISCHARGE_SUMMARY"
    assert C.parse_cls('{"form_code":"CONSENT_ADMISSION","blank":false}', V) is None and C.parse_cls("nope", V) is None
def test_shadow_logs_disagreement_without_text():
    d = tempfile.mkdtemp(); log = shadow.ShadowLog(d + "/s.jsonl")
    reader = lambda items: ['{"form_code":"ADMISSION_SLIP","blank":false,"title_text":"x"}', '{"form_code":"UNSURE","blank":false,"title_text":null}', "garbage"]
    items = [dict(id=pid(i), jpeg=b"") for i in range(3)]; pipe = {pid(i): dict(form_code="DISCHARGE_SUMMARY", decided_by="panel_cheap", agreement=0.8) for i in range(3)}
    recs = shadow.shadow_batch(items, pipe, reader, "r7", log, vocab=V)
    assert [r["disagree"] for r in recs] == [True, False, False] and [r["answered"] for r in recs] == [True, False, False] and recs[2]["model_form_code"] is None
    rows = [json.loads(l) for l in open(d + "/s.jsonl")]; assert len(rows) == 3 and not any(k in rows[0] for k in ("text", "transcription", "patient_name"))
def _rcr(tmp, blind=()):
    from test_cycle_hygiene import fake_rcr
    fake_rcr_dir = fake_rcr(); import shutil; shutil.copytree(fake_rcr_dir, tmp, dirs_exist_ok=True)
    os.makedirs(tmp + "/student/data", exist_ok=True); wj(tmp + "/student/data/manifest.jsonl", [dict(key=b, blind="blind_x", blind_truth="ADMISSION_SLIP") for b in blind]); return tmp
def test_harvest_trust_rules_and_exclusions():
    d = tempfile.mkdtemp(); rcr = _rcr(d + "/rcr", [pid(9)])
    p = [dict(id=pid(1), form_code="DISCHARGE_SUMMARY", decided_by="title_rule"), dict(id=pid(2), form_code="ADMISSION_SLIP", decided_by="panel_cheap", agreement=1.0),
         dict(id=pid(3), form_code="ADMISSION_SLIP", decided_by="panel_cheap", agreement=0.8), dict(id=pid(4), form_code="ADMISSION_SLIP", decided_by="opus_vote"),
         dict(id=pid(9, 3), form_code="ADMISSION_SLIP", decided_by="title_rule"),      # same FILE as a blind page -> excluded
         dict(id=pid(5), form_code="NOT_IN_CATALOGUE", decided_by="title_rule"), dict(id=pid(6), form_code="ADMISSION_SLIP", decided_by="panel_full", agreement=1.0)]
    wj(d + "/p.jsonl", p); wj(d + "/r.jsonl", [dict(id=pid(2), form_code="CONSENT_HOSPITALIZATION", decision="correct"), dict(id=pid(6), form_code="ADMISSION_SLIP", decision="reject")]); open(d + "/ex.txt", "w").write(SHA(7) + "\n")
    rows, S = harvest.harvest([d + "/p.jsonl"], [d + "/r.jsonl"], [], [d + "/ex.txt"], vocab=V, rcr=rcr)
    assert set(rows) == {pid(1), pid(2), pid(4), pid(6)} and rows[pid(2)]["trust"] == "review" and rows[pid(2)]["form_code"] == "CONSENT_HOSPITALIZATION" and S["review_overrode_pipeline"] == 1
    assert pid(3) not in rows and pid(9, 3) not in rows and pid(5) not in rows
def test_build_cls_set_caps_unsure_and_no_excluded():
    d = tempfile.mkdtemp(); rcr = _rcr(d + "/rcr", [pid(900)])
    trusted = [dict(id=pid(i), form_code="DISCHARGE_SUMMARY" if i % 2 else "ADMISSION_SLIP", blank=False, title_text="t", trust="title_rule") for i in range(1, 801)] + [dict(id=pid(901), form_code="BLANK_OR_STRUCK_THROUGH", blank=True, title_text=None, trust="opus_adjudicated")]
    tr, va, S = build_cls_set.build(trusted, [pid(2000 + i) for i in range(100)], cap=100, k=1.0, unsure_frac=0.05, vocab=V, rcr=rcr)
    assert S["unsure_rows"] + sum(r["stratum"] == "UNSURE" for r in va) <= 0.06 * (S["train"] + S["val"]) + 1 and S["blank_rows"] >= 1
    assert all(set(json.loads(r["target"])) == {"form_code", "blank", "title_text"} for r in tr + va) and not {r["file"] for r in tr} & {r["file"] for r in va}
    assert S["train"] + S["val"] < 800
def _pred(truth, answers): return {i: dict(form_code=a) for i, a in zip(truth, answers)}
def test_scorecard_gate():
    T = {pid(i): dict(key=pid(i), blind="blind_rcr", blind_truth="ADMISSION_SLIP", src="X", family="F", decided_by="panel_cheap") for i in range(40)}
    good = scorecard.score(_pred(T, ["ADMISSION_SLIP"] * 38 + ["UNSURE", "DISCHARGE_SUMMARY"]), T); worse = scorecard.score(_pred(T, ["ADMISSION_SLIP"] * 30 + ["DISCHARGE_SUMMARY"] * 10), T)
    panel = scorecard.score(_pred(T, ["ADMISSION_SLIP"] * 39 + ["DISCHARGE_SUMMARY"]), T)
    assert abs(good["untitled"]["unsure"] - 1 / 40) < 1e-9 and abs(good["all"]["acc_answered"] - 38 / 39) < 1e-9
    assert scorecard.promote(good, None, None)[0] and not scorecard.promote(worse, good, panel)[0] and not scorecard.promote(good, None, panel)[0]
    many = scorecard.score(_pred(T, ["ADMISSION_SLIP"] * 20 + ["UNSURE"] * 20), T); assert not scorecard.promote(many, None, None)[0]     # UNSURE 50% > 20%
def test_trigger_rules_and_budget():
    now = time.time(); st = dict(last_train_ts=now - 5 * 86400, last_full_retrain_ts=now - 10 * 86400, trained_labels=1000, trained_codes=["ADMISSION_SLIP", "DISCHARGE_SUMMARY"], trained_hospitals=["EHRC"], spent_month_usd=10)
    assert trigger.check(st, 1500, [], ["ADMISSION_SLIP", "DISCHARGE_SUMMARY"], ["EHRC"], now=now)["action"] == "none"
    assert trigger.check(st, 3000, [], ["ADMISSION_SLIP", "DISCHARGE_SUMMARY"], ["EHRC"], now=now)["action"] == "continuation"
    assert "new hospital" in " ".join(trigger.check(st, 1000, [], ["ADMISSION_SLIP", "DISCHARGE_SUMMARY"], ["EHRC", "NEWH"], now=now)["reasons"])
    sh = [dict(ts=now - 86400, answered=True, disagree=i < 20) for i in range(250)]; assert "disagreement" in " ".join(trigger.check(st, 1000, sh, ["ADMISSION_SLIP", "DISCHARGE_SUMMARY"], ["EHRC"], now=now)["reasons"])
    st2 = dict(st, spent_month_usd=70); assert trigger.check(st2, 3500, [], ["ADMISSION_SLIP", "DISCHARGE_SUMMARY"], ["EHRC"], planned_usd=40, now=now)["action"] == "blocked_budget"
    assert trigger.check(dict(st, last_full_retrain_ts=now - 100 * 86400), 1000, [], ["ADMISSION_SLIP", "DISCHARGE_SUMMARY"], ["EHRC"], now=now)["action"] == "full_retrain"
