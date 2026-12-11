"""Refuter round 2 (link-resolver-oref) on 55d85a6. Synthetic fixtures only. strict xfail = confirmed defect."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
import pytest
from helpers import *
from classifier.resolver import config as C, ladder as L, uhid as U
from classifier.resolver.registry import Registry

YES = lambda ev, c: {"verdict": "same", "candidate": c[0]["id"], "reason": ""}


def _r(i, u, n, g, a, h=RC):
    return {"individual_id": i, "kx_uhid": u, "old_kx_uhids": "", "name": n, "gender": g, "age": a, "hospital_uid": h}


def run(reg_rows, rows, visits=(), **hooks):
    recs, _ = L.Resolver(Registry(reg_rows, visits), C.load(), **hooks).resolve([{"file": f, "batch": b, "row": r} for f, b, r in rows])
    return {r["file"]: r for r in recs}


@pytest.mark.parametrize("name,age_sex", [("Ravi Kumar", "41/M"), ("Ravi", "")])
def test_r4_never_links_uncorroborated_confusable(name, age_sex):
    # page patient unregistered; registry neighbour differs by 3<->8. No IP, no date: R2 refuses, R4 must not see it.
    r = run([_r("n1", "UHID-512345", "Ravi Kumar", "M", "40")],
            [("f", "b", idrow(uhid="UHID-512845", name=name, age_sex=age_sex))], adjudicate=YES, confirm=YES)["f"]
    assert r["status"] == "unresolved", r["rung"]


def test_r2_still_refuses_uncorroborated_confusable():
    r = run([_r("n1", "UHID-512345", "Ravi Kumar", "M", "40")], [("f", "b", idrow(uhid="UHID-512845", name="Ravi Kumar", age_sex="41/M"))])["f"]
    assert r["status"] == "unresolved"


def test_dropped_digit_fanout_is_bounded_to_registry():
    known = {f"UHID-{n:06d}" for n in range(100000, 1000000)}
    assert len(U.near_misses("UHID-512345", known)) <= 20
    # a 5-digit read reaches hundreds of dense-registry neighbours (documented MINOR, not asserted as a defect)
    assert len(U.near_misses("UHID-51234", known)) > 100


def test_r4_bare_uhid_on_shared_uhid_is_refused():
    pick = lambda ev, c: {"verdict": "same", "candidate": "UHID-300003", "reason": ""}
    recs, _ = resolve([("f", "b", idrow(uhid="UHID-300003", name="", age_sex="F"))], adjudicate=pick, confirm=pick)
    assert recs["f"]["status"] == "unresolved"


# ---- fix round 2 (builder) ----
def _ravi(uhid, **k):
    reg_rows = [_r("n1", "UHID-512345", "Ravi Kumar", "M", "40")]
    vis = [{"uhid": "UHID-512345", "encounter_id": "IP-4401", "hospital_uid": RC, "visit_type": "IP", "visit_date": "2026-09-10", "discharge_date": "2026-09-14"}]
    return run(reg_rows, [("f", "b", idrow(uhid=uhid, name="Ravi Kumar", age_sex="41/M", **k))], vis, adjudicate=YES, confirm=YES)["f"]


def test_r4_receives_no_candidates_when_only_uncorroborated(  ):
    seen = []
    def adj(e, c): seen.append(c); return YES(e, c)
    run([_r("n1", "UHID-512345", "Ravi Kumar", "M", "40")], [("f", "b", idrow(uhid="UHID-512845", name="Ravi", age_sex=""))], adjudicate=adj, confirm=adj)
    assert seen == []


def test_r4_gets_confusable_candidate_once_date_or_ip_agree():
    seen = []
    def adj(e, c): seen.append(c); return {"verdict": "cannot_tell"}
    reg_rows = [_r("n1", "UHID-512345", "Ravi Kumar", "M", "40")]
    vis = [{"uhid": "UHID-512345", "encounter_id": "IP-4401", "hospital_uid": RC, "visit_type": "IP", "visit_date": "2026-09-10", "discharge_date": "2026-09-14"}]
    run(reg_rows, [("f", "b", idrow(uhid="UHID-512845", name="Ravi", age_sex="", date="2026-09-12"))], vis, adjudicate=adj, confirm=adj)
    assert len(seen) == 1 and seen[0][0]["id"] == "n1"


def test_dropped_digit_read_needs_ip_not_just_date():
    assert _ravi("UHID-51234", date="2026-09-12")["status"] == "unresolved"                       # date + name + age/sex: not enough
    r = _ravi("UHID-51234", date="2026-09-12")
    assert r["rung_verdicts"]["R2"]["reason"] == "indel_needs_ip"
    ok = _ravi("UHID-51234", ip="IP-4401", date="2026-09-12")
    assert ok["status"] == "linked" and ok["individual_id"] == "n1"
    assert _ravi("UHID-512845", date="2026-09-12")["status"] == "linked"                          # table confusion + date still fine


def test_doubled_digit_is_also_length_change():
    assert _ravi("UHID-5123445", date="2026-09-12")["status"] == "unresolved"
