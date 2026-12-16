import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "resolver"))
from helpers import idrow, BR
from classifier.identity import normalize as N
from classifier.resolver import config as C
from classifier.resolver.registry import Registry
from classifier.ehbr_link import uhidfix as UF, propagate as P

CFG = C.load_profile("ehbr")
ALT = "Altius Hospitals"


def reg():
    r = lambda i, u, n, g, a, old="": {"individual_id": i, "kx_uhid": u, "old_kx_uhids": old, "name": n, "gender": g, "age": a, "hospital_uid": BR}
    return Registry([r("a1", "AH2223/000736", "Ramesh Kumar", "M", "45"), r("a2", "AH2223/003539", "Sunita Rao", "F", "50"),
                     r("a3", "AH2122/000123", "Lakshmi Devi", "F", "60"), r("a4", "AH2324/000050", "Anil Shetty", "M", "40", '["AH2223/000900"]'),
                     r("a5", "AH2223/000740", "Priya Nair", "F", "30")], [])


def rec(file, sha, status="unresolved", iid=None, reason="R1:uhid_not_found"):
    return {"file": file, "unit_sha256": sha, "status": status, "individual_id": iid, "patient_uhid": None, "reasons": [] if status == "linked" else [reason], "flags": []}


def row(uhid, name="Ramesh Kumar", age_sex="45/M", sha="u", ip=""): return idrow(uhid=uhid, name=name, age_sex=age_sex, hospital=ALT, sha=sha, ip=ip)


def go(recs, rows, confirm=None): return UF.run(recs, rows, reg(), CFG, confirm=confirm)


def test_canonical_ah_fixes():
    for raw, want in [("AH2223/0000736", "AH2223/000736"), ("AH2223l000736", "AH2223/000736"), ("AH2223I736", "AH2223/000736"), ("AH2223|736", "AH2223/000736"),
                      ("AH212/736", "AH2122/000736"), ("AH2223-000736", "AH2223/000736"), ("AH2223/00000000736", "AH2223/000736")]:
        assert N.normalize_uhid(raw) == want, raw
    assert N.canonical_ah("AH2829/000001") is None and N.canonical_ah("AH2223/1234567") is None
    assert N.is_valid_kx_uhid("AH2627/12") and not N.is_valid_kx_uhid("AH2829/12") and N.is_valid_kx_uhid("uhid-5")


def test_gap_links_and_checks_old_kx_uhids():
    rows = {"s1": row("AH2223l0000736", sha="s1"), "s2": row("AH2223/000900", "Anil Shetty", "40/M", sha="s2")}
    out, n = go([rec("AH2223-000736/f", "s1"), rec("AH2324-000050/f", "s2")], rows)
    assert out[0]["individual_id"] == "a1" and out[1]["individual_id"] == "a4" and n["linked_gap"] == 2      # a4 is found by its OLD uhid


def test_gap_needs_agreeing_name():
    out, n = go([rec("AH2223-000736/f", "s1")], {"s1": row("AH2223l0000736", name="Someone Else", sha="s1")})
    assert out[0]["status"] != "linked" and n["refused_name"] == 1


def test_bare_seq_needs_sibling_and_equal_folder():
    rows = {"a": row("AH2223/000736", sha="a"), "b": row("736", sha="b"), "c": row("UHID-736", sha="c"), "d": row("737", sha="d")}
    base = [rec("AH2223-000736/f1", "a", "linked", "a1"), rec("AH2223-000736/f2", "b"), rec("AH2223-000736/f3", "c"), rec("AH2223-000736/f4", "d")]
    out, n = go(base, rows)
    assert out[1]["individual_id"] == "a1" and out[2]["individual_id"] == "a1" and out[1]["status"] == "linked" and out[2]["status"] == "linked" and n["linked_bare_seq"] == 2
    assert out[3]["status"] != "linked"                                            # 737 != folder 736
    out, n = go(base[1:2], {"b": rows["b"]})                                       # no sibling linked: never on its own
    assert out[0]["status"] != "linked" and n["bare_no_sibling"] == 1


def test_bare_seq_vetoes_and_one_person_per_file():
    rows = {"a": row("AH2223/000736", sha="a"), "b": row("736", name="Lakshmi Devi", age_sex="60/F", sha="b"), "c": row("736", age_sex="45/F", sha="c"), "x": row("AH2122/000123", "Lakshmi Devi", "60/F", sha="x"), "d": row("736", sha="d")}
    out, _ = go([rec("AH2223-000736/f1", "a", "linked", "a1"), rec("AH2223-000736/f2", "b"), rec("AH2223-000736/f3", "c")], rows)
    assert out[1]["status"] != "linked" and out[2]["status"] != "linked"           # name differs / sex differs
    out, n = go([rec("AH2223-000736/f1", "a", "linked", "a1"), rec("AH2223-000736/f1", "x", "linked", "a3"), rec("AH2223-000736/f1", "d")], rows)
    assert out[2]["status"] != "linked" and n.get("refused_two_people") == 1                                            # the file already names two people
    assert P.double_linked(out) == P.double_linked([out[0], out[1]])


def test_not_uhid_numbers_become_no_uhid():
    rows = {"i": row("UHID-4455", sha="i", ip="4455"), "fy": row("AH2223", sha="fy"), "lab": row("UHID-004321", sha="lab"), "real": row("UHID-98765", sha="real")}
    out, n = go([rec("AH2223-000736/f%d" % k, s) for k, s in enumerate(rows)], rows)
    assert [UF.DL.first_reason(o) for o in out[:3]] == ["no_uhid"] * 3 and n["not_a_uhid"] == 3
    assert UF.DL.first_reason(out[3]) == "uhid_not_found"                          # an unexplained number stays as it was


def test_near_matches_need_opus_and_name():
    yes = lambda ev, c, ctx=None: {"verdict": "same", "candidate": c[0]["uhid"], "reason": ""}
    no = lambda ev, c, ctx=None: {"verdict": "different", "candidate": "", "reason": ""}
    rows = {"e": row("AH2223/000735", sha="e"), "t": row("AH2223/36", sha="t"), "w": row("AH2122/000736", sha="w"), "n": row("AH2223/000735", "Someone Else", sha="n")}
    recs = [rec("AH2223-000736/f%d" % k, s) for k, s in enumerate(rows)]
    out, n = go(recs, rows)                                                        # no model: nothing links
    assert all(o["status"] != "linked" for o in out) and n["near_needs_confirm"] == 3
    out, n = go(recs, rows, confirm=yes)
    assert [o["status"] for o in out] == ["linked", "linked", "linked", "unresolved"] and n["linked_near"] == 3 and out[0]["individual_id"] == "a1"
    out, n = go(recs, rows, confirm=no)
    assert all(o["status"] != "linked" for o in out)
    wrong = lambda ev, c, ctx=None: {"verdict": "same", "candidate": "AH9999/000001", "reason": ""}
    assert go(recs, rows, confirm=wrong)[0][0]["status"] != "linked"


def test_folder_not_in_registry_left_alone():
    rows = {"s": row("AH2223/000736", sha="s")}
    out, n = go([rec("AH2526-009999/f", "s")], rows)
    assert out[0]["status"] != "linked" and UF.DL.first_reason(out[0]) == "not_in_even_registry" and n["not_in_even_registry"] == 1


def test_blocks_and_other_reasons_kept():
    rows = {"s": row("AH2223l0000736", sha="s")}
    for reason in ("a_b_conflict", "mixed_identity", "name_mismatch", "relationship_name", "no_uhid"):
        r = rec("AH2223-000736/f", "s", reason=reason)
        out, _ = go([r], rows)
        assert out[0] == r
    r = rec("AH2223-000736/f", "s"); r["reasons"] = ["R1:uhid_not_found", "a_b_conflict"]
    assert go([r], rows)[0][0]["status"] != "linked"


def test_folder_sibling_contradiction():
    rows = {"a": row("AH2223/000736", sha="a"), "p": row("AH2223/000740", "Priya Nair", "30/F", sha="p")}
    out, n = go([rec("AH2223-000736/f1", "a", "linked", "a1"), rec("AH2223-000736/f2", "p", reason="R1:uhid_not_found")], {**rows, "p": row("AH2223l0000740", "Priya Nair", "30/F", sha="p")})
    assert out[1]["status"] != "linked" and n["refused_folder"] == 1                # another patient's number in a folder whose patient is already linked


def test_block_in_any_rung_is_kept_by_all_three():
    from classifier.ehbr_link import noreg as NR, blocks as B
    rows = {"s": row("AH2223l0000736", sha="s"), "a": row("AH2223/000736", sha="a")}
    for extra in (["R2:blocked:baby_page_vs_adult_record"], ["R3:age_contradiction"], ["R2:outside_record"], ["a_b_conflict"]):
        r = rec("AH2223-000736/f", "s"); r["reasons"] = ["R1:uhid_not_found"] + extra
        assert B.has_block(r)
        assert go([r], rows)[0][0]["status"] != "linked"
    # propagate and noreg: first reason is propagable, a later rung carries the block
    prow = {"a": idrow(ip="IP-1234", sha="a"), "b": idrow(uhid="", name="", age_sex="", ip="IP-1234", sha="b")}
    b = rec("f", "b", reason="R1:no_uhid"); b["reasons"].append("R2:blocked:other_patient")
    out, _ = P.propagate([rec("f", "a", "linked", "i1"), b], prow, __import__("helpers").reg(), CFG)
    assert out[1]["status"] != "linked"
    nrow = idrow(uhid="", name="Ramesh Kumar", age_sex="45/M", date="2026-07-11", sha="n")
    r = NR.resolve_noreg(b, nrow, __import__("helpers").reg(), CFG, confirm=lambda ev, c, ctx=None: {"verdict": "same", "candidate": c[0]["uhid"]})
    assert r["status"] != "linked" and r["noreg"] == "kept_block"
    clean = rec("f", "b", reason="R1:no_uhid")
    assert NR.resolve_noreg(clean, nrow, __import__("helpers").reg(), CFG, confirm=lambda ev, c, ctx=None: {"verdict": "same", "candidate": c[0]["uhid"]})["status"] == "linked"


def test_runb_lifts_listed_not_floored():
    from classifier.ehbr_link import runb_lifts as RL
    old = [{**rec("f", "u1"), "reasons": ["a_b_conflict"]}, {**rec("g", "u2", "linked", "a1")}, {**rec("h", "u3", "linked", "a1")}]
    new = [rec("f", "u1", "linked", "a1"), {**rec("g", "u2"), "reasons": ["no_uhid"]}, rec("h", "u3", "linked", "a1")]
    new[0]["rung"] = "R1"
    out, s = RL.lifts(new, old, {"u1": idrow(sha="u1")}, {})
    assert len(out) == 1 and out[0]["runb_reason"] == ["a_b_conflict"] and out[0]["new_individual_id"] == "a1"
    assert s["runb_linked_now_unlinked_by_reason"] == {"no_uhid": 1} and new[0]["status"] == "linked"       # the lift stands: no floor
