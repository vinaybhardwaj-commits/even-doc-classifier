import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "resolver"))
from helpers import *
from classifier.resolver import config as C
from classifier.ehbr_link import propagate as P, noreg as NR, dupcheck as D

CFG = C.load_profile("ehbr")


def rec(file, sha, status="unresolved", iid=None, reason="no_uhid"):
    return {"file": file, "unit_sha256": sha, "status": status, "individual_id": iid, "patient_uhid": None, "reasons": [] if status == "linked" else [reason], "flags": []}


def test_propagate_same_ip_in_file():
    rows = {"a": idrow(ip="IP-1234", sha="a"), "b": idrow(uhid="", name="", age_sex="", ip="IP-1234", sha="b")}
    out, n = P.propagate([rec("f", "a", "linked", "i1"), rec("f", "b")], rows, reg(), CFG)
    assert out[1]["status"] == "linked" and out[1]["individual_id"] == "i1" and n["prop_ip"] == 1


def test_propagate_window_dates():
    rows = {"a": idrow(sha="a"), "b": idrow(uhid="", name="", age_sex="", date="2026-07-12", sha="b")}
    out, n = P.propagate([rec("f", "a", "linked", "i1"), rec("f", "b")], rows, reg(), CFG)
    assert out[1]["status"] == "linked" and n["prop_window"] == 1


def test_propagate_date_outside_window_stays():
    rows = {"a": idrow(sha="a"), "b": idrow(uhid="", name="", age_sex="", date="2026-01-01", sha="b")}
    out, _ = P.propagate([rec("f", "a", "linked", "i1"), rec("f", "b")], rows, reg(), CFG)
    assert out[1]["status"] != "linked"


def test_propagate_keeps_block_reason_and_contradiction():
    rows = {"a": idrow(sha="a"), "b": idrow(uhid="", name="Lakshmi Devi", age_sex="60/F", ip="IP-1234", sha="b"), "c": idrow(uhid="", name="", age_sex="", ip="IP-1234", sha="c")}
    out, _ = P.propagate([rec("f", "a", "linked", "i1"), rec("f", "b"), rec("f", "c", reason="a_b_conflict")], rows, reg(), CFG)
    assert out[1]["status"] != "linked" and out[2]["status"] != "linked"


def test_propagate_never_two_people():
    rows = {"a": idrow(sha="a"), "x": idrow("UHID-200002", "Lakshmi Devi", "60/F", sha="x"), "b": idrow(uhid="", name="", age_sex="", ip="IP-1234", sha="b")}
    recs = [rec("f", "a", "linked", "i1"), rec("f", "x", "linked", "i2"), rec("f", "b")]
    out, n = P.propagate(recs, rows, reg(), CFG)
    assert out[2]["status"] != "linked" and n["skipped_two_people"] == 1
    assert list(P.double_linked(out)) == ["f"]          # the pre-existing two-person file is reported, not extended
    assert P.double_linked(P.propagate([rec("g", "a", "linked", "i1"), rec("g", "b")], rows, reg(), CFG)[0]) == {}


def test_propagate_cross_file_same_folder_ip():
    rows = {"a": idrow(ip="IP-1234", sha="a"), "b": idrow(uhid="", name="", age_sex="", ip="IP-1234", sha="b")}
    out, _ = P.propagate([rec("d/f1", "a", "linked", "i1"), rec("d/f2", "b")], rows, reg(), CFG)
    assert out[1]["individual_id"] == "i1"
    out, _ = P.propagate([rec("d/f1", "a", "linked", "i1"), rec("e/f2", "b")], rows, reg(), CFG)
    assert out[1]["status"] != "linked"


def noid(name="Ramesh Kumar", age_sex="45/M", date="2026-07-11", **k): return idrow(uhid="", name=name, age_sex=age_sex, date=date, **k)


def test_noreg_scores_and_confirm():
    yes = lambda ev, c, ctx=None: {"verdict": "same", "candidate": c[0]["uhid"], "reason": ""}
    r = NR.resolve_noreg(rec("f", "s"), noid(), reg(), CFG, confirm=yes)
    assert r["status"] == "linked" and r["individual_id"] == "i1" and r["rung"] == "NOREG"
    no = lambda ev, c, ctx=None: {"verdict": "cannot_tell", "candidate": "", "reason": ""}
    r = NR.resolve_noreg(rec("f", "s"), noid(), reg(), CFG, confirm=no)
    assert r["status"] == "unresolved" and r["candidates"][0]["uhid"] == "UHID-100001" and r["noreg"] == "opus_cannot_tell"
    r = NR.resolve_noreg(rec("f", "s"), noid(), reg(), CFG)
    assert r["status"] == "unresolved" and r["noreg"] == "needs_confirm"


def test_noreg_opus_must_name_the_same_candidate():
    wrong = lambda ev, c, ctx=None: {"verdict": "same", "candidate": "UHID-999", "reason": ""}
    assert NR.resolve_noreg(rec("f", "s"), noid(), reg(), CFG, confirm=wrong)["status"] == "unresolved"


def test_noreg_vetoes():
    for row in (noid(age_sex="45/F"), noid(age_sex="80/M"), noid(name="Baby of Ramesh Kumar")):
        r = NR.resolve_noreg(rec("f", "s"), row, reg(), CFG)
        assert not r["candidates"] or r["candidates"][0]["uhid"] != "UHID-100001", row


def test_noreg_weak_name_below_threshold():
    r = NR.resolve_noreg(rec("f", "s"), noid(name="Kumar", age_sex="", date=""), reg(), CFG)
    assert r["noreg"] in ("below_threshold", "no_candidate") and r["status"] == "unresolved"


def test_dup_hash_text_and_non_dup():
    text = " ".join(f"w{i}" for i in range(40))
    ex = [{"id": "m1", "form_type": "DS", "date": "2026-07-14", "sha256": "h1", "text": text}]
    assert D.find_duplicate({"sha256": "h1"}, ex)["how"] == "hash"
    assert D.find_duplicate({"form_type": "DS", "date": "2026-07-15", "text": text + " extra"}, ex)["how"] == "text"
    assert D.find_duplicate({"form_type": "LAB", "date": "2026-07-14", "text": text}, ex) is None
    assert D.find_duplicate({"form_type": "DS", "date": "2026-09-01", "text": text}, ex) is None
    assert D.find_duplicate({"form_type": "DS", "date": "2026-07-14", "text": "short"}, [{**ex[0], "text": "short"}]) is None
    keep, dups = D.mark_duplicates([{"member": "m", "form_type": "DS", "date": "2026-07-14", "text": text}, {"member": "n", "form_type": "DS", "date": "2026-07-14", "text": text}], {"m": ex})
    assert len(keep) == 1 and dups[0]["duplicate_of"]["id"] == "m1"
