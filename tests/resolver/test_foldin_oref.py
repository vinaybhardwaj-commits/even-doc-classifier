"""Refuter (resolver-foldin-oref) tests for the fold-in. Synthetic data only. Each xfail(strict=True) pins a defect found in
review: it fails today and must start passing (then drop the marker) when the defect is fixed."""
import json
import pytest
from classifier.resolver import config as C, ladder as L, issuer as I, adjudicate_bedrock as AB, names as NM
from classifier.resolver.meter import Meter
from classifier.resolver.stagecache import StageCache
from helpers import idrow, reg

BCFG = C.load_batch()


def run(rows, cfg=None, **hooks):
    recs, _ = L.Resolver(reg(), cfg or BCFG, **hooks).resolve([{"file": f, "batch": b, "row": r} for f, b, r in rows])
    return {r["file"]: r for r in recs}


def fam(extra, **kw):
    return run([("a", "F1", idrow(sha="a")), ("b", "F1", extra)], **kw)       # folder patient: UHID-100001, 45/M


# ---- defaults: batch-only rules stay off in the reviewed config ----
def test_batch_only_rules_off_by_default():
    d = C.load()
    assert d["family"] is False and d["r4_name_date"] is False and d["reread_pages"] == 0 and d["admission_single_no_date"] is False


# ---- conflict A: a printed UHID the normaliser cannot parse is ignored by the family check ----
@pytest.mark.xfail(strict=True, reason="FAMILY: unparseable printed UHID (UHD- prefix) of another registered patient is not a contradiction")
def test_family_unparseable_uhid_of_other_registered_patient_blocks():
    r = fam(idrow(uhid="UHD-200002", name="", age_sex="", sha="b"))["b"]
    assert r["rung"] != "FAMILY"


@pytest.mark.xfail(strict=True, reason="FAMILY: a non-Even patient number + child age joins an adult folder patient (no age check)")
def test_family_child_page_with_foreign_number_does_not_join_adult():
    r = fam(idrow(uhid="OHPU12LO1167305", name="", age_sex="3 Year(s)/Male", hospital="", date="2026-07-12", sha="b"))["b"]
    assert r["rung"] != "FAMILY"


# ---- a model 'different' verdict must stop the folder family ----
@pytest.mark.xfail(strict=True, reason="FAMILY runs after R4 said 'different' for the folder patient")
def test_family_does_not_override_model_different():
    row = idrow(uhid="", name="Ramesh Kumar", age_sex="45/M", date="2026-07-12", sha="b")
    adj = lambda e, c, ctx=None: {"verdict": "different", "candidate": "UHID-100001", "reason": "child on page"}
    r = fam(row, adjudicate=adj, confirm=adj)["b"]
    assert r["status"] == "unresolved"


# ---- baby rules ----
@pytest.mark.xfail(strict=True, reason="'Babyof X' (OCR-joined) is not recognised as a baby page")
def test_joined_babyof_is_baby():
    assert NM.is_baby("Babyof Priya Rao") and NM.baby_parent_name("Babyof Priya Rao") == "Priya Rao"


@pytest.mark.xfail(strict=True, reason="a relative-labelled Even number (mother's MRN) becomes the page UHID")
def test_issuer_mother_mrn_is_not_patient_uhid():
    f = I.fields_of({"page": 1, "numbers": [{"number": "200002", "label": "MRN of Mother", "issuer": "even", "institution": "Even"}],
                     "patient_name": "Lakshmi Devi", "is_relative_or_attender_name": False})
    assert f.get("uhid") != "200002"


# ---- conflict B: R1/R2 link on page 1 while another read of the same file shows a different registered patient ----
@pytest.mark.xfail(strict=True, reason="R2 ignores row['reads']: other passes show another registered patient (newborn page in mother's file)")
def test_r2_not_automatic_when_other_reads_show_another_registered_patient():
    row = idrow(uhid="UHID-100001", name="Ramesh Kumar", sha="b", date="2026-07-12")
    row["reads"] = [{"uhid": "UHID-100001", "patient_name": "Ramesh Kumar"}, {"uhid": "UHID-200002", "ip_number": "IP-55", "patient_name": "Lakshmi Devi", "age_sex": "60/F"}]
    r = run([("b", "", row)])["b"]
    assert r["status"] != "linked" or r["rung"] not in ("R1", "R2")


# ---- cached model answers are reused for a different candidate set ----
CANDS = [{"id": "i1", "uhid": "UHID-100001", "names": ["Ramesh Kumar"], "gender": "M", "age": 45.0, "visits": []},
         {"id": "i5", "uhid": "UHID-100081", "names": ["Suresh Gowda"], "gender": "M", "age": 50.0, "visits": []}]


class Cl:
    def __init__(self): self.calls = 0
    def converse(self, **kw):
        self.calls += 1
        return {"usage": {}, "output": {"message": {"content": [{"text": json.dumps({"decision": "cannot_tell", "candidate_uhid": "", "reason": ""})}]}}}


@pytest.mark.xfail(strict=True, reason="online: a cached answer without 'cands' (the 11 Dec caches) is reused for any candidate set")
def test_online_reasks_when_cached_answer_has_no_candidate_list(tmp_path):
    co = StageCache(str(tmp_path / "opus.jsonl")); co.put("s1", {"decision": "same", "candidate_uhid": "UHID-100001", "reason": ""})
    cl = Cl()
    AB.make_page_adjudicator(lambda s, n: [b"x"], Meter(5), co, client=cl)({"document_dates": []}, CANDS, ctx={"sha256": "s1"})
    assert cl.calls == 1


@pytest.mark.xfail(strict=True, reason="offline replay: cached answer reused although it was given for another candidate set")
def test_offline_does_not_reuse_answer_for_other_candidates(tmp_path):
    co = StageCache(str(tmp_path / "opus.jsonl")); co.put("s1", {"decision": "same", "candidate_uhid": "UHID-100001", "reason": "", "cands": ["UHID-100001"]})
    out = AB.make_page_adjudicator(None, Meter(5), co, offline=True)({"document_dates": []}, CANDS, ctx={"sha256": "s1"})
    assert out["verdict"] == "cannot_tell"


# ---- meter: spend stops at the cap, resumes counting from disk ----
def test_meter_blocks_further_calls_and_persists(tmp_path):
    p = str(tmp_path / "cost.json")
    m = Meter(0.01, p); m.add("opus", inp=10_000)          # $0.04 > cap
    cl = Cl()
    out = None
    try: AB.make_page_adjudicator(lambda s, n: [b"x"], m, None, client=cl)({"document_dates": []}, CANDS[:1], ctx={"sha256": "s9"})
    except Exception as e: out = type(e).__name__
    assert out == "CapReached" and cl.calls == 0
    assert Meter(1.0, p).cost["usd"] == pytest.approx(0.04)
