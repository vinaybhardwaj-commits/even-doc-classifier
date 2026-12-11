"""PATH B (folder-number anchor, page-verified). Synthetic data only."""
import pytest
from helpers import idrow
from classifier.resolver.registry import Registry
from classifier.resolver import folder_anchor as FA

BR = "F8jrPHlVTWsvNtB1Iz0k"
HOSP = "Altius Hospitals, HBR Layout, Bengaluru"


def _reg(extra=()):
    r = lambda i, u, n, g, dob: {"individual_id": i, "kx_uhid": u, "old_kx_uhids": "", "name": n, "gender": g, "age": "", "dob": dob, "hospital_uid": BR}
    rows = [r("p1", "AH2122/000417", "Meena Sample", "F", "1980-06-15"), r("p2", "AH2122/000477", "Karthik Demo", "M", "1990-02-02"),
            r("p3", "AH2223/000012", "Latha Example", "F", "1960-09-09"), r("p4", "AH2122/000411", "Zoya", "F", "2001-03-03"),
            r("p5", "AH2223/000100", "Ravi Kumar Sample", "M", "1975-01-01"), r("p6", "AH2122/000500", "Meena Sample", "F", "1980-06-15"), *extra]
    return Registry(rows, [])


def row(name="", age_sex="", date="2022-02-10", uhid="", sha="s"):
    return idrow(uhid=uhid, name=name, age_sex=age_sex, hospital=HOSP, date=date, sha=sha)


def run(items, reg=None):
    """items: (file, folder, idrow) -> {file: record}"""
    files = [{"file": f, "sha256": r["sha256"], "batch": "EHBR/" + b} for f, b, r in items]
    ids = {r["sha256"]: r for _, _, r in items}
    return {x["file"]: x for x in FA.link_b(files, ids, reg or _reg())}


F1 = "AH2122-000417"


def test_name_agrees_links_on_pages_not_folder_alone():
    out = run([("a", F1, row("Meena Sample", "41/F", sha="a")), ("b", F1, row("Karthik Demo", "41/F", sha="b"))])
    assert out["a"]["status"] == "linked" and out["a"]["patient_uhid"] == "AH2122/000417" and out["a"]["rung"] == "B-name"
    assert out["b"]["status"] == "unlinked" and out["b"]["reasons"] == ["name_disagrees"]     # folder number alone never links


def test_folder_number_spelling_is_canonicalised():
    for b in ("AH2122_417", "ah2122 000417", "AH2122-000417"):
        assert run([("a", b, row("Meena Sample", "41/F"))])["a"]["status"] == "linked", b


def test_relationship_names_never_count():
    out = run([("a", F1, row("W/o Meena Sample", "", sha="a"))])
    assert out["a"]["reasons"] == ["nameless_no_verified_sibling"]
    out = run([("a", F1, row("Meena Sample", "41/F", sha="a")), ("b", F1, row("D/o Meena Sample", "", sha="b"))])
    assert out["b"]["status"] == "linked" and out["b"]["rung"] == "B-folder"


def test_other_registered_uhid_on_a_page_blocks():
    out = run([("a", F1, row("Meena Sample", "41/F", uhid="AH2122-000477"))])
    assert out["a"]["reasons"] == ["other_registered_uhid"]
    assert run([("a", F1, row("Meena Sample", "41/F", uhid="AH2122-000417"))])["a"]["status"] == "linked"    # her own number is fine


def test_sex_and_age_gates():
    assert run([("a", F1, row("Meena Sample", "41/M"))])["a"]["reasons"] == ["sex_contradiction"]
    assert run([("a", F1, row("Meena Sample", "43/F"))])["a"]["status"] == "linked"          # within 3 y of 41.6
    assert run([("a", F1, row("Meena Sample", "46/F"))])["a"]["reasons"] == ["age_contradiction"]
    assert run([("a", F1, row("Meena Sample", "", date=""))])["a"]["status"] == "linked"      # nothing to compare


def test_nameless_file_needs_verified_sibling_and_no_contradiction():
    items = [("a", F1, row("Meena Sample", "41/F", sha="a")), ("b", F1, row("", "", date="2022-02-12", sha="b")),
             ("c", F1, row("", "", date="2025-01-01", sha="c")), ("d", F1, row("", "41/M", sha="d"))]
    out = run(items)
    assert out["b"]["status"] == "linked" and out["b"]["rung"] == "B-folder"
    assert out["c"]["reasons"] == ["date_outside_admissions"]            # existing folder-family rule
    assert out["d"]["reasons"] == ["sex_contradiction"]
    assert run([("b", F1, row("", "", sha="b"))])["b"]["reasons"] == ["nameless_no_verified_sibling"]


def test_single_token_registry_name():
    assert run([("a", "AH2122-000411", row("Zoya", "21/F"))])["a"]["status"] == "linked"


def test_duplicate_in_two_folders_links_to_matching_folder_only():
    page = row("Meena Sample", "41/F", sha="d")
    out = run([("d1", F1, page), ("d2", "AH2122-000477", page)])
    assert out["d1"]["status"] == "linked" and out["d1"]["individual_id"] == "p1"
    assert out["d2"]["status"] == "unlinked"                                  # its folder patient is someone else
    # both folders' patients carry the page name -> ambiguous
    out = run([("d1", F1, page), ("d2", "AH2122-000500", page)])
    assert out["d1"]["reasons"] == out["d2"]["reasons"] == ["duplicate_ambiguous"]
    # neither
    out = run([("d1", F1, row("Someone Else", "", sha="e")), ("d2", "AH2122-000477", row("Someone Else", "", sha="e"))])
    assert out["d1"]["status"] == "unlinked" and out["d2"]["status"] == "unlinked"


def test_folder_not_in_registry_never_links_by_name_search():
    F = "AH2223-000999"
    for r in (row("Ravi Kumar Sample", "47/M"), row("Ravi Sample", "47/M"), row("Ravi", "47/M")):
        out = run([("a", F, r)])["a"]
        assert out["status"] == "unlinked" and out["reasons"] == ["not_in_kx"], out                 # a name+age+sex match alone is never enough


def test_folder_not_in_registry_links_on_a_page_printing_a_different_registered_uhid():
    F = "AH2223-000999"
    ok = row("Ravi Kumar Sample", "47/M", uhid="AH2223-000100")
    out = run([("a", F, ok)])["a"]
    assert out["status"] == "linked" and out["individual_id"] == "p5" and out["rung"] == "B-page-uhid"
    assert run([("a", F, row("Ravi Kumar Sample", "60/M", uhid="AH2223-000100"))])["a"]["status"] == "unlinked"      # age
    assert run([("a", F, row("Ravi Kumar Sample", "47/F", uhid="AH2223-000100"))])["a"]["status"] == "unlinked"      # sex
    assert run([("a", F, row("Ravi", "47/M", uhid="AH2223-000100"))])["a"]["status"] == "unlinked"                   # one name token
    assert run([("a", F, row("Karthik Demo", "47/M", uhid="AH2223-000100"))])["a"]["status"] == "unlinked"          # name of someone else


def _outside_file(name, age_sex):
    pages = [{"page": 1, "uhid": "AH2122-000417", "ip_number": "", "patient_name": "Meena Sample", "age_sex": "41/F", "hospital": HOSP, "document_date": "2022-02-10"},
             {"page": 2, "uhid": "", "ip_number": "", "patient_name": name, "age_sex": age_sex, "hospital": "Sunrise Diagnostics Pvt Ltd", "document_date": "2022-02-11"}]
    r = row("Meena Sample", "41/F", sha="o"); r["pages"] = pages
    return r


def test_outside_report_of_another_person_blocks_path_b():
    assert run([("o", F1, _outside_file("Suresh Nair", "76/M"))])["o"]["reasons"] == ["outside_page_other_person"]    # sex
    assert run([("o", F1, _outside_file("Anita Nair", "13/F"))])["o"]["reasons"] == ["outside_page_other_person"]    # age > 3 y off
    assert run([("o", F1, _outside_file("Meena S", "41/F"))])["o"]["status"] == "linked"                              # shares a token
    assert run([("o", F1, _outside_file("Anita Nair", "40/F"))])["o"]["status"] == "linked"                           # no token, but age/sex fit
    assert run([("o", F1, _outside_file("Dr Suresh Nair", "76/M"))])["o"]["status"] == "linked"                       # a doctor's name is not a patient
    assert FA.combine([{"file": "x", "status": "linked", "individual_id": "p1", "patient_uhid": "u", "flags": [], "rung": "R2"}],
                      [{"file": "x", "sha256": "s", "status": "unlinked", "reasons": ["outside_page_other_person"], "flags": [], "individual_id": None}])[0][0]["reasons"] == ["a_b_conflict"]


def test_non_ah_folder_is_not_path_b():
    assert run([("a", "123456", row("Meena Sample", "41/F"))])["a"]["reasons"] == ["folder_not_ah_named"]


def test_combine_flags_disagreements():
    A = lambda f, i, st="linked": {"file": f, "status": st, "individual_id": i, "patient_uhid": "U" + str(i), "flags": [], "rung": "R2"}
    B = lambda f, i: {"file": f, "sha256": f, "status": "linked" if i else "unlinked", "individual_id": i, "patient_uhid": "U" + str(i), "flags": [], "rung": "B-name", "reasons": []}
    final, cnt = FA.combine([A("x", "p1"), A("y", "p1"), A("z", "p2"), A("w", None, "unresolved")], [B("x", "p1"), B("y", "p2"), B("z", None), B("w", "p3")])
    d = {r["file"]: r for r in final}
    assert d["x"]["status"] == "linked" and d["x"]["paths"] == "A+B"
    assert d["y"]["status"] == "unresolved" and d["y"]["reasons"] == ["ab_disagree"] and d["y"]["individual_id"] is None
    assert d["z"]["status"] == "linked" and d["z"]["paths"] == "A"
    assert d["w"]["status"] == "linked" and d["w"]["paths"] == "B" and "linked_by_path_b_only" in d["w"]["flags"]
    assert cnt == {"both_agree": 1, "disagree": 1, "a_only": 1, "b_only": 1}


def test_twin_propagation_only_inside_one_top_folder():
    fin = lambda f, st, i=None: {"file": f, "status": st, "individual_id": i, "patient_uhid": i, "flags": [], "reasons": [], "paths": "A" if i else "none"}
    files = [{"file": "x1", "sha256": "S", "batch": "T1"}, {"file": "x2", "sha256": "S", "batch": "T1"},
             {"file": "y1", "sha256": "U", "batch": "T1"}, {"file": "y2", "sha256": "U", "batch": "T2"},
             {"file": "z1", "sha256": "V", "batch": "T1"}, {"file": "z2", "sha256": "V", "batch": "T1"}]
    final = [fin("x1", "linked", "p1"), fin("x2", "unresolved"), fin("y1", "linked", "p1"), fin("y2", "unresolved"),
             fin("z1", "linked", "p1"), fin("z2", "linked", "p2")]
    out, n = FA.propagate_twins(final, files)
    d = {r["file"]: r for r in out}
    assert n == 1 and d["x2"]["status"] == "linked" and d["x2"]["individual_id"] == "p1" and "propagated_twin" in d["x2"]["flags"]
    assert d["y2"]["status"] == "unresolved"                                  # copies under two different top folders: never
    assert d["z1"]["individual_id"] == "p1" and d["z2"]["individual_id"] == "p2"


def _two(p1, p2):
    base = lambda n, name, a, d: {"page": n, "uhid": "", "ip_number": "", "patient_name": name, "age_sex": a, "hospital": HOSP, "document_date": d}
    r = row(p1[0], p1[1], sha="x"); r["pages"] = [base(1, *p1, "2022-02-10"), base(2, *p2, "2022-02-11")]
    return run([("x", F1, r)])["x"]


def test_every_page_is_checked_not_page_one_only():
    assert _two(("Meena Sample", "41/F"), ("Meena Sample", "41/F"))["status"] == "linked"
    assert _two(("Meena Sample", "41/F"), ("Syed Hussain", "41/F"))["reasons"] == ["page_name_disagrees"]    # a disagreeing name BLOCKS
    assert _two(("Meena Sample", "41/F"), ("Meena Sample", "7m/Male"))["reasons"] == ["sex_contradiction"]    # sex on page 2
    assert _two(("Meena Sample", "41/F"), ("Meena Sample", "63/F"))["reasons"] == ["age_contradiction"]       # age on page 2
    assert _two(("Meena Sample", "41/F"), ("Dr. Rao Kumar", ""))["status"] == "linked"                          # doctor names are not the patient
    assert _two(("Meena Sample", "41/F"), ("W/o Someone Else", ""))["status"] == "linked"                     # relationship names never count either way


def test_dob_never_blanks_the_registry_age():
    from datetime import date
    from classifier.resolver import score as S
    reg = Registry([{"individual_id": "q", "kx_uhid": "AH2122/000417", "old_kx_uhids": "", "name": "Meena Sample", "gender": "F", "age": "44", "dob": "1980-06-15", "hospital_uid": BR},
                    {"individual_id": "r", "kx_uhid": "AH2122/000418", "old_kx_uhids": "", "name": "Asha Test", "gender": "F", "age": "", "dob": "1980-06-15", "hospital_uid": BR}], [])
    assert reg.inds["q"]["age"] == 44.0                                                          # given age is kept next to the dob
    assert 41 < S.effective_age({"dates": [date(2022, 2, 10)]}, reg.inds["r"]) < 42               # no age column: age at the document date
    assert S.effective_age({"dates": []}, reg.inds["r"]) > 44                                       # no date: today, never None


def _pgs(*pages):
    base = lambda n, name, a, d, uhid="", ip="": {"page": n, "uhid": uhid, "ip_number": ip, "patient_name": name, "age_sex": a, "hospital": HOSP, "document_date": d}
    r = row(pages[0][0], pages[0][1], sha="x")
    r["pages"] = [base(i + 1, *p) for i, p in enumerate(pages)]
    return run([("x", F1, r)])["x"]["reasons"]


def test_disagreeing_name_is_a_refusal_only_when_clearly_another_person():
    own = ("Meena Sample", "41/F", "2022-02-10", "", "IPNO-11")
    # zero token overlap + the page's own identity evidence -> another person
    assert _pgs(own, ("Syed Hussain", "41/F", "2022-02-11", "AH2223-009999", "IPNO-11")) == ["page_name_other_person"]      # a different (unregistered) UHID
    assert _pgs(own, ("Syed Hussain", "41/F", "2022-02-11", "", "IPNO-99")) == ["page_name_other_person"]                  # a different IP number
    # no evidence beyond the name: cannot tell
    assert _pgs(own, ("Syed Hussain", "41/F", "2022-02-11", "", "IPNO-11")) == ["page_name_disagrees"]
    # spelling / partial overlap stays a 'cannot tell', even with a different IP or UHID
    assert _pgs(own, ("Meena Samples", "41/F", "2022-02-11", "AH2223-009999", "IPNO-99")) == ["page_name_disagrees"]
    assert _pgs(own, ("Meena Rao", "41/F", "2022-02-11", "", "IPNO-99")) == ["page_name_disagrees"]                         # shares a token
    assert _pgs(own, ("Mina Sampl", "41/F", "2022-02-11", "", "IPNO-99")) == ["page_name_disagrees"]                       # OCR variants of both tokens


def test_other_person_refusal_unlinks_a_but_variance_does_not():
    A = {"file": "x", "status": "linked", "individual_id": "p1", "patient_uhid": "AH2122/000417", "flags": [], "rung": "R2"}
    mk = lambda why: {"file": "x", "sha256": "s", "status": "unlinked", "reasons": [why], "flags": [], "individual_id": None}
    assert FA.combine([A], [mk("page_name_other_person")])[0][0]["reasons"] == ["a_b_conflict"]
    assert FA.combine([A], [mk("page_name_disagrees")])[0][0]["status"] == "linked"
