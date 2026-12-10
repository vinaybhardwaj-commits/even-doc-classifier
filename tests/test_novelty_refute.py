"""Adversarial tests for classifier/novelty (refuter rcr-novelty-oref). Synthetic data only; the dev-set check
skips when ~/mrd_dev/novdev is absent and prints no page content. Strict xfail = confirmed defect."""
import csv, hashlib, json, os, sys
import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "classifier", "novelty"))
sys.path.insert(0, os.path.join(ROOT, "classifier"))
import flag, cluster, propose

TITLES, CATCH, ROWS = flag.load_catalogue()
CFG = json.load(open(os.path.join(ROOT, "classifier", "panel_config.json")))["classify"]
FULL = CFG["cheap_models"] + CFG["full_extra_models"]


def flagged(votes, final="X"):
    return "low_agreement" in flag.flag_page("p", "", votes, final, TITLES, CATCH)["reasons"]


# ---------------------------------------------------------------- 1. agreement denominator vs panel_decide
def panel_decide_full_share(votes):
    """panel_decide.classify_page: n_top / len(all 9 models asked); INVALID/missing count as non-agreeing."""
    ok = [v for v in votes.values() if v and not v.startswith("INVALID")]
    if not ok: return 0.0
    top = max(set(ok), key=ok.count)
    return ok.count(top) / len(FULL)


def test_full_unanimous_not_flagged():
    assert not flagged({m: "A" for m in FULL})


def test_invalid_votes_count_as_disagreement():
    v = {m: "A" for m in FULL[:5]} | {FULL[5]: "B"} | {m: "INVALID:X" for m in FULL[6:]}   # 5/6 valid, 5/9 fixed
    assert panel_decide_full_share(v) < CFG["full_agree"]
    assert flagged(v)


def test_missing_full_model_counts_as_disagreement():
    v = {m: "A" for m in FULL[:5]} | {FULL[5]: "B", FULL[6]: "C", FULL[7]: "D"}           # 8 answered, 5/8 vs 5/9
    assert panel_decide_full_share(v) < CFG["full_agree"]
    assert flagged(v)


DEV = os.path.expanduser("~/mrd_dev/novdev")


@pytest.mark.skipif(not os.path.exists(os.path.join(DEV, "final_untitled.jsonl")), reason="dev set not on this host")
def test_dev_flag_matches_final_agreement():
    fin = {j["id"]: j for j in map(json.loads, open(os.path.join(DEV, "final_untitled.jsonl")))}
    bad = [p["id"] for p in flag.run(DEV, None) if fin[p["id"]].get("decided_by") != "panel_cheap"
           and ("low_agreement" in p["reasons"]) != (fin[p["id"]]["agreement"] < CFG["full_agree"])]
    assert len(bad) == 0, f"{len(bad)} mismatches"


# ---------------------------------------------------------------- 2. title fuzz on the real catalogue
KNOWN_OK = [("C0NSENT F0RM F0R PR0CEDURE AND TREATMENT", "CONSENT_PROCEDURE_TREATMENT"),
            ("Consent form for procedure & treatment.", "CONSENT_PROCEDURE_TREATMENT"),
            ("Dischrge Sumary", "DISCHARGE_SUMMARY"), ("Disch. Summary", "DISCHARGE_SUMMARY"),
            ("Pt. Rights & Responsibilities", "PATIENT_RIGHTS_RESPONSIBILITIES"),
            ("Out-Patient Record (OPD)", "OPD_RECORD"), ("Blood Transfusion Monitoring Form", "BLOOD_TRANSFUSION_MONITORING")]


@pytest.mark.parametrize("t,code", KNOWN_OK)
def test_noisy_known_titles_match(t, code):
    assert flag.title_match(t, TITLES)[1] == code


NOVEL = ["Wound Care Chart", "Pain Assessment Chart", "Consent for Haemodialysis", "Ventilator Settings Chart",
         "Insulin Sliding Scale Chart", "Consent Form for Organ Donation", "APACHE IV SCORING", "Covid-19 Screening Form",
         "Restraint Monitoring Chart", "Lab Requisition Form", "EEG REPORT", "PFT REPORT", "HIV CONSENT"]


@pytest.mark.parametrize("t", NOVEL)
def test_novel_titles_stay_unmatched(t):
    assert flag.title_match(t, TITLES)[1] is None


# over-match: short titles hit a different short catalogue key at >= 0.85
def test_dexa_not_death_report():
    assert flag.title_match("DEXA REPORT", TITLES)[1] is None


def test_ipd_card_not_opd_record():
    assert flag.title_match("IPD CARD", TITLES)[1] is None


# under-match: header words, page suffix, form number, bilingual titles, abbreviations -> false novelty
UNDER = [("EVEN HOSPITAL DISCHARGE SUMMARY", "DISCHARGE_SUMMARY"), ("Discharge Summary Page 1 of 2", "DISCHARGE_SUMMARY"),
         ("EVEN/MC/FORM/V1/2025/032 CONSENT FORM FOR PROCEDURE AND TREATMENT", "CONSENT_PROCEDURE_TREATMENT"),
         ("Discharge Summary / डिस्चार्ज सारांश", "DISCHARGE_SUMMARY"), ("OPD Record", "OPD_RECORD"),
         ("X-RAY LEFT KNEE JOINT AP & LATERAL", "XRAY_REPORT"), ("INFORMED CONSENT FOR LSCS", "CONSENT_LSCS")]


@pytest.mark.parametrize("t,code", UNDER[:4])
def test_known_title_with_extra_words_matches(t, code):
    assert flag.title_match(t, TITLES)[1] == code


@pytest.mark.parametrize("t,code", UNDER[4:])
@pytest.mark.xfail(strict=True, reason="abbreviation/synonym titles (OPD Record, LSCS, X-RAY knee): safe-direction miss, flags a known form for review; out of scope")
def test_known_title_abbreviated_matches(t, code):
    assert flag.title_match(t, TITLES)[1] == code


# ---------------------------------------------------------------- catch-all reason
def test_catch_all_can_fire_on_a_votable_code():
    votable = {r["form_code"] for r in ROWS if r["form_code"] != "NOT_A_FORM_TITLE"}
    assert CATCH & votable


# ---------------------------------------------------------------- 3. proposals truncated at maxTokens
class TruncMock:
    def __init__(self): self.calls = []
    def converse(self, **kw):
        self.calls.append(kw)
        return {"stopReason": "max_tokens", "output": {"message": {"content": [{"text": '{"decision":"new","reason":"cut'}]}},
                "usage": {"inputTokens": 1, "outputTokens": kw["inferenceConfig"]["maxTokens"]}}


def test_max_tokens_budget():
    assert propose.build_request([(b"x", "png")], {})["inferenceConfig"]["maxTokens"] >= 1500


def test_no_blind_retry_on_max_tokens():
    m = TruncMock()
    propose.propose(m, [(b"x", "png")], {}, sleep=lambda s: None)
    assert len(m.calls) == 1 or m.calls[-1]["inferenceConfig"]["maxTokens"] > m.calls[0]["inferenceConfig"]["maxTokens"]


# ---------------------------------------------------------------- 4. cost rules
def test_cost_rules():
    a = propose.build_request([(b"1", "png")], {"A": 1}); b = propose.build_request([(b"2", "png")] * 4, {"B": 9})
    assert json.dumps(a["system"]) == json.dumps(b["system"])            # rows re-read from disk each call
    assert a["system"][-1] == {"cachePoint": {"type": "default"}} and "ttl" not in json.dumps(a["system"]) + json.dumps(a["inferenceConfig"])
    assert "temperature" not in a["inferenceConfig"] and a["modelId"] == "global.anthropic.claude-opus-5-5"


# ---------------------------------------------------------------- 5. writes: never the catalogue, only out_dir
class OkMock:
    def converse(self, **kw):
        return {"output": {"message": {"content": [{"text": '{"decision":"existing","existing_code":"A","reason":"r","new":null}'}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1, "cacheReadInputTokens": 100}}


def test_main_writes_only_out_dir(tmp_path, monkeypatch):
    dev = tmp_path / "dev"; (dev / "pages").mkdir(parents=True)
    ids = ["s1", "s2"]
    (dev / "ids.txt").write_text("\n".join(ids))
    (dev / "final_untitled.jsonl").write_text("".join(json.dumps({"id": i, "form_code": "X"}) + "\n" for i in ids))
    for k, m in enumerate(FULL):
        (dev / f"cls_{m}.jsonl").write_text("".join(json.dumps({"id": i, "form_code": f"C{k % 4}"}) + "\n" for i in ids))
    for i in ids: (dev / "pages" / f"{i}.png").write_bytes(b"\x89PNG fake")
    h = hashlib.sha256(open(flag.CAT_CSV, "rb").read()).hexdigest()
    monkeypatch.setattr(propose, "check_session", lambda: "arn")
    monkeypatch.setattr(propose, "make_client", lambda: OkMock())
    monkeypatch.setattr(propose.time, "sleep", lambda s: None)
    before = set(os.listdir(tmp_path))
    out = tmp_path / "out"
    propose.main(str(dev), str(out))
    assert sorted(os.listdir(out)) == ["catalogue_proposals.csv", "novelty_report.jsonl"]
    assert set(os.listdir(tmp_path)) == before | {"out"}
    assert hashlib.sha256(open(flag.CAT_CSV, "rb").read()).hexdigest() == h
    rep = [json.loads(l) for l in open(out / "novelty_report.jsonl")]
    assert set(rep[0]) == {"id", "reason", "cluster"}                    # no title/votes/page text in the report


def test_default_out_dir_outside_repo():
    src = open(propose.__file__).read()
    assert '~/mrd_dev/novdev' in src and not os.path.realpath(os.path.expanduser("~/mrd_dev")).startswith(os.path.realpath(ROOT))


# ---------------------------------------------------------------- re-review of fe6dfe2 (token-level title match)
@pytest.mark.parametrize("t", [pytest.param("CONS", marks=pytest.mark.xfail(strict=False, reason="passes since catalogue v1.3.1 dropped the bare CONSENT title; the stub rule itself is unchanged")),
                               pytest.param("ADVI", marks=pytest.mark.xfail(strict=True, reason="4-char prefix rule: a lone stub matches ADVICE keys at score 1.0"))])
def test_four_letter_stub_does_not_match(t):
    assert flag.title_match(t, TITLES)[1] is None


@pytest.mark.parametrize("t", ["CONSENT FOR HAEMODIALYSIS", "HIV CONSENT FORM", "DIALYSIS CONSENT FORM", "NURSING CHECKLIST",
                               "PAIN CHART", "ICU CHART", "GLUCOSE CHART", "DIET CHART", "EVEN HOSPITAL", "PAGE 2 OF 3", "FORM NO 12"])
def test_token_match_no_new_overmatch(t):
    assert flag.title_match(t, TITLES)[1] is None


def test_max_tokens_returns_error_with_usage_and_no_retry():
    m = TruncMock()
    p, u = propose.propose(m, [(b"x", "png")], {}, sleep=lambda s: None)
    assert p["decision"] == "error" and "max_tokens" in p["reason"] and len(m.calls) == 1 and u["outputTokens"] == 2500


@pytest.mark.parametrize("t,code", [("FOLLOWUP ADVICE", None), ("NORMALDISCHARGE", None), ("PAN CRD", None)])
@pytest.mark.xfail(strict=True, reason="regression vs 6b00b41: merged tokens / typo in a <=3-char token lose short-title matches")
def test_short_title_single_typo_still_matches(t, code):
    want = {"FOLLOWUP ADVICE": "FOLLOW UP ADVICE", "NORMALDISCHARGE": "NORMAL DISCHARGE", "PAN CRD": "PAN CARD"}[t]
    assert flag.title_match(t, TITLES)[1] == TITLES[want]
