"""Fix round 1 (refuter link-resolver-oref). One test per finding; complements test_refuter_oref.py."""
import pytest
from helpers import *
from classifier.resolver import config as C, uhid as U, calibrate as K, names as NM, evidence as E
from classifier.identity import normalize as N
from classifier.resolver.registry import Registry
from classifier.resolver import ladder as L


def run(reg_rows, rows, visits=(), cfg=None, **hooks):
    recs, _ = L.Resolver(Registry(reg_rows, visits), cfg or C.load(), **hooks).resolve([{"file": f, "batch": b, "row": r} for f, b, r in rows])
    return {r["file"]: r for r in recs}


def _r(i, u, n, g, a): return {"individual_id": i, "kx_uhid": u, "old_kx_uhids": "", "name": n, "gender": g, "age": a, "hospital_uid": RC}


YES = lambda ev, c: {"verdict": "same", "candidate": c[0]["id"], "reason": ""}


# BLOCKER / MAJOR: R4 evidence floor
def test_r4_never_sees_unanchored_candidates():
    seen = []
    def adj(e, c): seen.append(c); return {"verdict": "cannot_tell"}
    blank = {"sha256": "b", "pages": [{"page": 1, "uhid": "", "patient_name": "", "ip_number": "", "age_sex": "", "hospital": "", "document_date": ""}]}
    recs, _ = resolve([("a", "f", idrow(sha="a")), ("b", "f", blank), ("c", "g", idrow(uhid="", name="Ramesh Kumar", age_sex=""))], adjudicate=adj, confirm=adj)
    assert seen == [] and recs["b"]["status"] == "unresolved" and recs["c"]["status"] == "unresolved"


# MAJOR: individual id, not UHID
def test_r4_r5_compare_individual_ids_on_shared_uhid():
    def pick(who):
        return lambda e, c: {"verdict": "same", "candidate": next(x["id"] for x in c if x["id"] == who), "reason": ""}
    row = idrow(uhid="UHID-300003", name="", age_sex="F")
    got = resolve([("f", "b", row)], adjudicate=pick("i4"), confirm=pick("i4"))[0]["f"]
    assert got["status"] == "linked" and got["individual_id"] == "i4"
    got = resolve([("f", "b", row)], adjudicate=pick("i4"), confirm=pick("i3"))[0]["f"]
    assert got["status"] == "unresolved"                                   # R5 chose the other individual
    amb = lambda e, c: {"verdict": "same", "candidate": "UHID-300003", "reason": ""}
    assert resolve([("f", "b", row)], adjudicate=amb, confirm=amb)[0]["f"]["status"] == "unresolved"   # ambiguous bare UHID refused


# MAJOR: UHID edits
@pytest.mark.parametrize("page,known", [("UHID-123956", "UHID-123456"), ("UHID-123546", "UHID-123456"), ("UHID-124356", "UHID-123456"), ("UHID-100002", "UHID-100001")])
def test_no_arbitrary_substitution_or_transposition(page, known): assert U.near_misses(page, {known}) == {}


def test_indel_is_single_dropped_or_doubled_digit():
    assert U.near_misses("UHID-12346", {"UHID-123456"}) == {"UHID-123456": 1}
    assert U.near_misses("UHID-1234556", {"UHID-123456"}) == {"UHID-123456": 1}     # doubled 5
    assert U.near_misses("UHID-1234", {"UHID-123456"}) == {}                         # two dropped
    assert U.near_misses("UHID-123478", {"UHID-123456"}) == {}


# MAJOR: confusable needs corroboration
def test_confusable_anchor_needs_ip_or_date():
    reg_rows = [_r("n1", "UHID-512345", "Ravi Kumar", "M", "40")]
    vis = [{"uhid": "UHID-512345", "encounter_id": "IP-4401", "hospital_uid": RC, "visit_type": "IP", "visit_date": "2026-09-10", "discharge_date": "2026-09-14"}]
    r = run(reg_rows, [("f", "b", idrow(uhid="UHID-512845", name="Ravi Kumar", age_sex="41/M"))], vis)["f"]
    assert r["status"] == "unresolved" and r["rung_verdicts"]["R2"]["reason"] == "confusable_needs_corroboration"
    r = run(reg_rows, [("f", "b", idrow(uhid="UHID-512845", name="Ravi Kumar", age_sex="41/M", date="2026-09-12"))], vis)["f"]
    assert r["status"] == "linked" and r["rung"] == "R2"
    r = run(reg_rows, [("f", "b", idrow(uhid="UHID-512845", name="Ravi Kumar", age_sex="41/M", ip="IP-4401"))], vis)["f"]
    assert r["status"] == "linked"
    off = run(reg_rows, [("f", "b", idrow(uhid="UHID-512845", name="Ravi Kumar", age_sex="41/M"))], vis, C.load(confusable_needs_ip_or_date=False))["f"]
    assert off["status"] == "linked"                                          # switch is in config


# MAJOR: pages of two different registered patients
def test_two_registered_uhids_conflict_even_when_consecutive_or_confusable():
    r1 = reg()
    p = lambda u, n: {"page": 1, "uhid": u, "patient_name": n, "ip_number": ""}
    assert E.page_conflicts([p("UHID-100001", "Ramesh Kumar"), p("UHID-100081", "")], 2, r1) == [1]     # 0/8 confusable but both registered, different people
    assert E.page_conflicts([p("UHID-100001", "Ramesh Kumar"), p("UHID-100601", "")], 2, r1) == []      # 100601 is unregistered: a misread
    assert E.page_conflicts([p("UHID-100001", ""), p("UHID-100002", "")], 2, r1) == [1]


def test_old_uhid_of_same_individual_is_not_a_conflict():
    rows = [dict(_r("z", "UHID-555551", "Zed One", "M", "30"), old_kx_uhids="UHID-555559")]
    reg_ = Registry(rows, [])
    p = lambda u: {"page": 1, "uhid": u, "patient_name": "", "ip_number": ""}
    assert E.page_conflicts([p("UHID-555551"), p("UHID-555559")], 2, reg_) == []


# MAJOR: relationship markers
@pytest.mark.parametrize("n", ["Guardian Ramesh Kumar", "Attender Ramesh Kumar", "M/O Ramesh Kumar", "F/O Ramesh Kumar", "H/O Sita", "Sister of Ramesh Kumar",
                               "Relative of Ramesh Kumar", "Attendant Ramesh Kumar"])
def test_more_relationship_markers(n):
    assert N.has_relationship(n) and not N.name_agrees(n, "Ramesh Kumar")


def test_guardian_page_never_links():
    r = resolve([("f", "b", idrow(name="Guardian Ramesh Kumar"))])[0]["f"]
    assert r["status"] == "unresolved" and r["patient_uhid"] is None


@pytest.mark.parametrize("n", ["Ramesh Kumar", "Mohammed Rafi", "Mahesh Fernandes", "Hari Om"])
def test_plain_names_not_marked_as_relationship(n): assert not N.has_relationship(n)


# MINOR: added final consonant
@pytest.mark.parametrize("a,b", [("Mohammed Rafi", "Mohammed Rafiq"), ("Syed Ali", "Syed Alim"), ("Rafi", "Rafiq")])
def test_added_final_consonant_not_agreement(a, b): assert NM.similarity(a, b) < 0.85


def test_longer_names_with_drift_still_agree():
    assert NM.similarity("Manjunath", "Manjunatha") >= 0.85 and NM.similarity("Mohammed Rafi", "Muhammad Rafi") >= 0.85


# MINOR: calibrate uses individual id
def test_calibrate_mother_baby_swap_not_counted_correct():
    def rec(f, iid):
        return {"file": f, "rung": "R2", "status": "linked", "patient_uhid": "U3", "individual_id": iid,
                "rung_verdicts": {"R2": {"score": 20, "margin": 10, "top_uhid": "U3", "top_individual": iid, "shared_uhid": True, "anchor": True, "name_ok": True}}}
    recs = [rec("a", "i3"), rec("b", "i3"), rec("c", "i4")]
    labels = {"a": "U3#i3", "b": "U3#i4", "c": "U3"}      # b is a swap; c's plain-UHID label cannot confirm a shared UHID
    st = K.per_rung(recs, labels)["R2"]
    assert (st["linked"], st["correct"]) == (3, 1)
    assert K.is_correct("U1", "U1", "x", False) and not K.is_correct("U1", "U1", "x", True) and not K.is_correct("different", "U1", "x")
