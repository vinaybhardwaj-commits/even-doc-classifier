"""Adversarial tests for the link resolver (refuter link-resolver-oref). Synthetic fixtures only.
strict xfail = confirmed defect at f7f722c; remove the marker when fixed."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
import pytest
from helpers import *
from classifier.resolver import config as C, uhid as U, score as S, ladder as L
from classifier.resolver.registry import Registry


def _r(i, u, n, g, a, h=RC):
    return {"individual_id": i, "kx_uhid": u, "old_kx_uhids": "", "name": n, "gender": g, "age": a, "hospital_uid": h}


def run(reg_rows, rows, visits=(), **hooks):
    res = L.Resolver(Registry(reg_rows, visits), C.load(), **hooks)
    recs, _ = res.resolve([{"file": f, "batch": b, "row": r} for f, b, r in rows])
    return {r["file"]: r for r in recs}


# ---- UHID confusion table ----
def test_arbitrary_digit_substitution_is_not_confusable():
    assert U.near_misses("UHID-123956", {"UHID-123456"}) == {}


def test_unregistered_patient_does_not_land_on_neighbour_uhid():
    # page patient is NOT in the registry (new / lagging registration). Neighbour differs by 4->9 (not a confusion pair).
    reg_rows = [_r("n1", "UHID-512345", "Ravi Kumar", "M", "40")]
    visits = [{"uhid": "UHID-512345", "encounter_id": "IP-4401", "hospital_uid": RC, "visit_type": "IP",
               "visit_date": "2026-09-10", "discharge_date": "2026-09-14"}]
    r = run(reg_rows, [("f", "b", idrow(uhid="UHID-512395", name="Ravi Kumar", age_sex="41/M", date="2026-09-12"))], visits)["f"]
    assert r["status"] == "unresolved", (r["rung"], r["score"], r["margin"])


def test_confusable_only_anchor_with_population_features_does_not_link():
    reg_rows = [_r("n1", "UHID-512345", "Ravi Kumar", "M", "40")]
    r = run(reg_rows, [("f", "b", idrow(uhid="UHID-512845", name="Ravi Kumar", age_sex="41/M"))])["f"]   # 3<->8, 1 op
    assert r["status"] == "unresolved", (r["rung"], r["score"], r["margin"])


# ---- pages of two consecutive patients in one file ----
def test_file_with_two_consecutive_registry_uhids_is_not_linked():
    reg_rows = registry_rows() + [_r("i8", "UHID-100002", "Kavya N", "F", "30")]
    p1 = {"page": 1, "uhid": "UHID-100001", "ip_number": "", "patient_name": "Ramesh Kumar", "age_sex": "45/M", "hospital": HOSP, "document_date": ""}
    p2 = {"page": 2, "uhid": "UHID-100002", "ip_number": "", "patient_name": "", "age_sex": "", "hospital": HOSP, "document_date": ""}
    r = run(reg_rows, [("f", "b", idrow(pages=[p1, p2]))], visit_rows())["f"]
    assert r["status"] == "unresolved" and "mixed_pages" in r["flags"], (r["rung"], r["flags"])


# ---- relationship markers ----
@pytest.mark.parametrize("pn", ["Guardian Ramesh Kumar", "F/O Ramesh Kumar", "M/O Ramesh Kumar", "Attender Ramesh Kumar"])
def test_guardian_style_markers_never_name_match(pn):
    ind = reg().inds["i1"]
    ev = {"names": [pn], "name": pn}
    lab, _, _ = S._name_feature(ev, ind, C.load())
    assert lab not in ("agree", "baby_agree")


def test_wife_of_never_links_husband():
    r = one_default(idrow(name="W/O Ramesh Kumar", age_sex=""))
    assert r["status"] == "unresolved"


# ---- mother / baby share a UHID ----
def test_baby_page_with_shared_uhid_never_links_mother():
    r = one_default(idrow(uhid="UHID-300003", name="B/O Priya Rao", age_sex="2 D/F"))
    assert r["individual_id"] != "i3"


def test_mother_page_with_shared_uhid_never_links_baby():
    r = one_default(idrow(uhid="UHID-300003", name="Priya Rao", age_sex="28/F"))
    assert r["individual_id"] != "i4"


def test_r4_choice_is_per_individual_not_per_uhid():
    # page: shared UHID, no name, sex F, no age -> mother and baby both live, tied; R2 cannot link.
    def pick_baby(ev, cands):
        b = next(c for c in cands if any("baby" in n.lower() for n in c["names"]))
        return {"verdict": "same", "candidate": b["uhid"], "reason": "baby"}
    r = one_default(idrow(uhid="UHID-300003", name="", age_sex="F"), adjudicate=pick_baby, confirm=pick_baby)
    assert r["status"] == "unresolved" or r["individual_id"] == "i4", r["individual_id"]


# ---- R4+R5 without page anchor ----
def _yes(ev, cands): return {"verdict": "same", "candidate": cands[0]["uhid"], "reason": "x"}


def test_sibling_only_file_never_links_even_if_models_agree():
    rows = [("a", "fold", idrow(sha="a")), ("b", "fold", {"sha256": "b", "pages": [{"page": 1, "uhid": "", "patient_name": "",
                                                                               "ip_number": "", "age_sex": "", "hospital": "", "document_date": ""}]})]
    recs, _ = resolve(rows, adjudicate=_yes, confirm=_yes)
    assert recs["b"]["status"] == "unresolved", recs["b"]["rung"]


def test_name_only_candidate_never_links_even_if_models_agree():
    r = one_default(idrow(uhid="", name="Ramesh Kumar", age_sex=""), adjudicate=_yes, confirm=_yes)
    assert r["status"] == "unresolved", r["rung"]


def test_r4_without_r5_agreement_never_links():
    no = lambda ev, c: {"verdict": "cannot_tell", "candidate": "", "reason": ""}
    other = lambda ev, c: {"verdict": "same", "candidate": c[-1]["uhid"], "reason": ""}
    row = idrow(uhid="UHID-100601", name="Ramesh K", age_sex="")
    assert one_default(row, adjudicate=_yes, confirm=no)["status"] == "unresolved"
    assert one_default(row, adjudicate=_yes)["status"] == "unresolved"


# ---- names ----
@pytest.mark.parametrize("a,b", [("Mohammed Rafi", "Mohammed Rafiq"), ("Syed Ali", "Syed Alim")])
def test_distinct_common_names_do_not_agree(a, b):
    from classifier.resolver import names as NM
    assert NM.similarity(a, b) < C.load()["name_agree_sim"]


# ---- thresholds ----
def test_margin_exactly_threshold_links_and_just_below_does_not():
    row = idrow(uhid="UHID-100601", name="Ramesh Kumar", date="2026-07-12")
    r = one_default(row)
    m = r["margin"]
    assert one_default(row, cfg=C.load(T_margin=m))["status"] == "linked"
    assert one_default(row, cfg=C.load(T_margin=m + 0.001))["status"] == "unresolved"


# ---- Bedrock cost rules ----
def test_bedrock_cost_rules():
    from classifier.resolver import adjudicate_bedrock as B
    calls = []
    class Fake:
        def converse(self, **kw):
            calls.append(kw); return {"output": {"message": {"content": [{"text": '{"verdict":"cannot_tell","candidate":"","reason":""}'}]}}}
    adj = B.make_adjudicator(client=Fake())
    adj({"a": 1}, [{"uhid": "x"}]); adj({"b": 2}, [{"uhid": "y"}])
    assert calls[0]["system"] == calls[1]["system"] and "cachePoint" in calls[0]["system"][-1]
    assert all("temperature" not in (c.get("inferenceConfig") or {}) and "temperature" not in c for c in calls)
    import inspect
    assert inspect.signature(B.make_adjudicator).parameters["profile"].default == "page-classifier"


def one_default(row, cfg=None, **hooks):
    recs, _ = resolve([("f", "b1", row)], cfg, **hooks)
    return recs["f"]
