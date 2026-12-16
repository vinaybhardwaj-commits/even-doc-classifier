"""Altius / EHBR UHID convention (AHyyyy/nnnnnn). Synthetic data only: no real names, UHIDs or dates of birth."""
import csv, json
import pytest
from classifier.identity import normalize as N
from classifier.resolver import uhid as U, config as C, ladder as L
from classifier.resolver.registry import Registry
from classifier.resolver import registry_altius as RA
from helpers import idrow

BR = "F8jrPHlVTWsvNtB1Iz0k"
HOSP = "Even Hospitals Brigade Road"


# ---------- canonicalisation ----------
@pytest.mark.parametrize("raw,want", [
    ("AH2122-000417", "AH2122/000417"),          # hyphen (scans, folders)
    ("AH2122/000417", "AH2122/000417"),          # already canonical
    ("AH2122_417", "AH2122/000417"),             # underscore, unpadded
    ("ah2122 417", "AH2122/000417"),             # lowercase, space
    ("AH2122000417", "AH2122/000417"),           # no separator at all
    ("AH21-22/417", "AH2122/000417"),            # FY written 21-22
    ("AH 2223 . 12", "AH2223/000012"),           # dot + spaces
    ("AH2223-4O1", "AH2223/000401"),             # letter O in the sequence
    ("AH2223-OOO401", "AH2223/000401"),          # several O's
    ("UHID: AH2122-5", "AH2122/000005"),         # UHID label in front
    ("AH2122-1", "AH2122/000001"),               # 1-digit sequence
    ("AH2122-999999", "AH2122/999999"),          # 6-digit sequence
    ("AH9900-12", "AH9900-12"),                  # FY KX does not know (was a century-wrap canonical): verbatim
    ("AH2124-000417", "AH2124-000417"),          # bad FY (24 != 21+1): verbatim upper, never "fixed"
    ("ah2124-000417", "AH2124-000417"),          # ... also lower-case
    ("AH2122-0000417", "AH2122/000417"),         # 7 digits with an excess leading zero: stripped, padded to 6
    ("AH2122", "AH2122"),                        # FY only, no sequence
    ("AH5002", "AH5002"),                        # legacy short AH id stays as before
    ("AHO1", "AHO1"),                            # legacy: letters of AH untouched, not an Altius shape
    ("AH2122.417.7", None),                      # trailing junk with a non-allowed shape
    ("", None), (None, None),
])
def test_normalize_ah_table(raw, want):
    assert N.normalize_uhid(raw) == want


def test_uhid_prefix_behaviour_unchanged():
    for raw, want in [("123456", "UHID-123456"), ("UHID-12O45", "UHID-12045"), ("UHID No 12345", "UHID-12345"), ("UHID-12A45", None)]:
        assert N.normalize_uhid(raw) == want


def test_canonical_is_idempotent():
    for raw in ("AH2122-417", "AH2223_000012", "ah2324 7"):
        c = N.normalize_uhid(raw)
        assert N.normalize_uhid(c) == c


# ---------- near misses ----------
KNOWN = {"AH2122/000417", "AH2122/000477", "AH2223/000417", "AH2122/000418"}


def test_near_miss_on_sequence_digit():
    assert U.near_misses("AH2122-000412", KNOWN) == {"AH2122/000417": 1, "AH2122/000477": 2}     # 2<->7, then 1<->7
    assert U.near_misses("AH2122-000411", {"AH2122/000417"}) == {"AH2122/000417": 1}              # 1<->7


def test_near_miss_never_edits_the_financial_year():
    # same sequence, other FY: no edit may reach another FY (6<->8, 1<->7 are in the table)
    assert U.near_misses("AH2122-000417", {"AH2223/000417"}) == {}
    assert U.near_misses("AH2122-000417", {"AH2722/000417"}) == {}
    assert U.near_misses("AH2122-000417", {"AH2122/000417"}) == {}                # exact is not a near miss
    assert not U.equivalent("AH2122/000417", "AH2223/000417")
    assert not U.equivalent("AH2122/000417", "AH2128/000417")
    assert U.equivalent("AH2122/000417", "AH2122/000477")


def test_near_miss_budget_is_two_edits():
    assert U.near_misses("AH2122-000412", {"AH2122/000417"}) == {"AH2122/000417": 1}
    assert U.near_misses("AH2122-000412", {"AH2122/000477"}) == {"AH2122/000477": 2}
    assert U.near_misses("AH2122-000412", {"AH2122/060477"}) == {}                 # three edits


def test_letter_o_in_sequence_is_exact_not_a_confusion():
    assert U.parse("AH2122-0O0417") == ("AH", "2122/000417", 0)


# ---------- registry adapter ----------
SRC_HEAD = ["_id", "kx_uhid", "first_name", "last_name", "display_name", "dob", "gender", "old"]
SRC = [
    ["p1", "AH2122/000010", "Asha", "Test", "Asha Test", "1990-05-01", "FEMALE", "{}"],
    ["p2", "AH2223/000020", "Ravi", "Sample", "", "1975-01-31", "MALE", "{AH2122/000021}"],
    ["p3", "UHID-900003", "", "", "Mira Demo", "2001-12-12", "FEMALE", "{AH2122-30,UHID-900004}"],
    ["p4", "AH2122/000040", "Kiran", "Example", "K. Example", "", "1", "{}"],
    ["", "AH2122/000050", "No", "Id", "", "1980-01-01", "MALE", "{}"],
]


def test_registry_adapter_five_rows(tmp_path):
    src, dst = tmp_path / "in.csv", tmp_path / "out.csv"
    with open(src, "w", newline="") as f:
        w = csv.writer(f); w.writerow(SRC_HEAD); w.writerows(SRC)
    stats = RA.convert(str(src), str(dst))
    assert stats == {"rows_in": 5, "rows_out": 4, "without_dob": 1}          # the row without _id is dropped, never invented
    rows = {r["individual_id"]: r for r in csv.DictReader(open(dst))}
    assert rows["p1"]["name"] == "Asha Test" and rows["p1"]["alt_names"] == "[]" and rows["p1"]["gender"] == "F"
    assert rows["p1"]["age"] == "" and rows["p1"]["dob"] == "1990-05-01" and rows["p1"]["hospital_uid"] == BR
    assert json.loads(rows["p2"]["old_kx_uhids"]) == ["AH2122/000021"]
    assert rows["p3"]["name"] == "Mira Demo"                                   # display_name when no first/last
    assert json.loads(rows["p3"]["old_kx_uhids"]) == ["AH2122/000030", "UHID-900004"]   # old AH canonicalised
    assert rows["p4"]["alt_names"] == '["K. Example"]' and rows["p4"]["dob"] == ""
    reg = Registry.from_files(str(dst))
    assert reg.by_uhid["AH2122/000030"] == ["p3"] and reg.inds["p1"]["dob"].isoformat() == "1990-05-01"
    assert reg.inds["p1"]["age"] is None


# ---------- end to end (EHBR, synthetic) ----------
def _reg():
    r = lambda i, u, n, g, dob, old="": {"individual_id": i, "kx_uhid": u, "old_kx_uhids": old, "name": n, "gender": g, "age": "", "dob": dob, "hospital_uid": BR}
    return Registry([
        r("a1", "AH2122/000417", "Meena Sample", "F", "1980-06-15"),
        r("a2", "AH2122/000477", "Karthik Demo", "M", "1990-02-02"),
        r("a3", "AH2223/000012", "Latha Example", "F", "1960-09-09"),
        r("a4", "AH2122/000411", "Zoya Fakename", "F", "2001-03-03"),
    ], [])


def _run(rows, cfg=None):
    recs, _ = L.Resolver(_reg(), cfg or C.load()).resolve([{"file": f, "batch": b, "row": r} for f, b, r in rows])
    return {r["file"]: r for r in recs}


def _row(uhid, name, age_sex, date="2022-02-10", ip="", sha="s"):
    return idrow(uhid=uhid, name=name, age_sex=age_sex, hospital=HOSP, date=date, ip=ip, sha=sha)


def test_exact_read_in_any_spelling_links_pre_kx():
    for i, raw in enumerate(["AH2122-000417", "ah2122_417", "AH2122417", "AH21-22/417"]):
        r = _run([("f", "", _row(raw, "Meena Sample", "41/F"))])["f"]
        assert r["status"] == "linked" and r["patient_uhid"] == "AH2122/000417", raw
        assert r["admission_match_by"] == "pre_kx_altius" and "pre_kx_altius" in r["flags"]


def test_altius_era_ip_number_does_not_block_patient_link():
    r = _run([("f", "", _row("AH2122-000417", "Meena Sample", "41/F", ip="IPNO-777"))])["f"]
    assert r["status"] == "linked" and r["admission_ip"] is None


def test_near_miss_confirmed_by_name_links_and_is_flagged():
    r = _run([("f", "", _row("AH2122-000472", "Karthik Demo", "32/M"))])["f"]      # 2 for 7 -> a2
    assert r["status"] == "linked" and r["patient_uhid"] == "AH2122/000477" and "uhid_corrected" in r["flags"]


def test_near_miss_with_other_name_never_links():
    # page UHID is a confusion neighbour of a2 but the name is someone else's
    r = _run([("f", "", _row("AH2122-000472", "Someone Different", "32/M"))])["f"]
    assert r["status"] == "unresolved"
    # name agrees with a4 but the UHID is only a neighbour of a2 (a4 is 000411: not within two edits of 000472)
    r = _run([("f", "", _row("AH2122-000472", "Zoya Fakename", "21/F"))])["f"]
    assert r["status"] == "unresolved"


def test_wrong_financial_year_does_not_link():
    r = _run([("f", "", _row("AH2223-000417", "Meena Sample", "41/F"))])["f"]
    assert r["status"] == "unresolved"


def test_sex_contradiction_blocks():
    r = _run([("f", "", _row("AH2122-000417", "Meena Sample", "41/M"))])["f"]
    assert r["status"] == "unresolved"


def test_age_is_taken_at_the_document_date_not_today():
    # born 1980-06-15: 41 in Feb 2022 (links); the same page claiming 41 on a 2026 date would be 45 -> contradiction
    assert _run([("f", "", _row("AH2122-000417", "Meena Sample", "41/F", date="2022-02-10"))])["f"]["status"] == "linked"
    assert _run([("f", "", _row("AH2122-000417", "Meena Sample", "43/F", date="2022-02-10"))])["f"]["status"] == "linked"   # within 2 y
    assert _run([("f", "", _row("AH2122-000417", "Meena Sample", "47/F", date="2022-02-10"))])["f"]["status"] == "unresolved"
    assert _run([("f", "", _row("AH2122-000417", "Meena Sample", "41/F", date="2026-02-10"))])["f"]["status"] == "unresolved"


def test_no_document_date_skips_age_check_instead_of_using_today():
    r = _run([("f", "", _row("AH2122-000417", "Meena Sample", "41/F", date=""))])["f"]
    assert r["status"] == "linked"


def test_folder_alone_never_links():
    # a page with no UHID and no name in a folder whose other file links: the existing family rules decide, folder name never does
    rows = [("a", "AH2122-000417", _row("AH2122-000417", "Meena Sample", "41/F", sha="a")),
            ("b", "AH2122-000417", _row("", "", "", date="", sha="b"))]
    out = _run(rows)                                       # default config: family linking off
    assert out["a"]["status"] == "linked" and out["b"]["status"] == "unresolved"


def test_folder_family_still_checks_contradictions():
    cfg = C.load(family=True)
    rows = [("a", "F1", _row("AH2122-000417", "Meena Sample", "41/F", sha="a")),
            ("b", "F1", _row("", "Other Person", "41/F", date="", sha="b"))]
    assert _run(rows, cfg)["b"]["status"] == "unresolved"          # different_name_on_page


def test_altius_letterhead_is_ehbr():
    for h in ("Altius Hospitals, HBR Layout, Bengaluru", "ALTIUS HOSPITAL PVT. LTD.", "Altius Multispeciality Hospital"):
        assert N.normalize_hospital(h)[0] == BR
    assert N.normalize_hospital("Some Other Hospital")[0] == ""


# ---------- EHBR profile: relaxed page-mix rules ----------
def _pg(n, uhid, name, ip="", age_sex="41/F", date="2022-02-10"):
    return {"page": n, "uhid": uhid, "ip_number": ip, "patient_name": name, "age_sex": age_sex, "hospital": HOSP, "document_date": date}


def _multi(pages, sha="m"):
    p = pages[0]
    return idrow(uhid=p["uhid"], name=p["patient_name"], age_sex=p["age_sex"], hospital=p["hospital"], ip=p["ip_number"], date=p["document_date"], sha=sha, pages=pages)


def _both(pages):
    row = _multi(pages)
    return _run([("f", "", row)], C.load_batch())["f"], _run([("f", "", row)], C.load_ehbr())["f"]


def test_different_ip_numbers_with_agreeing_names_are_not_a_conflict():
    strict, relaxed = _both([_pg(1, "AH2122-000417", "Meena Sample", "IPNO-11"), _pg(2, "AH2122-000417", "Meena Sample", "IPNO-98")])
    assert strict["status"] == "unresolved" and "mixed_pages" in strict["flags"]
    assert relaxed["status"] == "linked" and relaxed["patient_uhid"] == "AH2122/000417" and "relaxed_conflict_ignored" in relaxed["flags"]


def test_unregistered_or_garbled_uhid_on_a_page_is_a_misread():
    strict, relaxed = _both([_pg(1, "AH2122-000417", "Meena Sample"), _pg(2, "AH2122-000999", "Meena Sample"), _pg(3, "AH2122-0004I7", "Meena Sample")])
    assert strict["status"] == "unresolved"
    assert relaxed["status"] == "linked" and relaxed["patient_uhid"] == "AH2122/000417"


def test_two_registered_patients_each_with_their_own_name_still_block():
    _, relaxed = _both([_pg(1, "AH2122-000417", "Meena Sample"), _pg(2, "AH2122-000477", "Karthik Demo", age_sex="32/M")])
    assert relaxed["status"] == "unresolved" and "mixed_pages" in relaxed["flags"]


def test_page_names_that_clash_still_block_even_when_uhid_is_shared():
    _, relaxed = _both([_pg(1, "AH2122-000417", "Meena Sample"), _pg(2, "AH2122-000417", "Karthik Demo")])
    assert relaxed["status"] == "unresolved"


def test_relationship_name_pages_still_do_not_link():
    _, relaxed = _both([_pg(1, "AH2122-000417", "W/o Meena Sample")])
    assert relaxed["status"] == "unresolved"


def test_default_profile_is_unchanged():
    assert C.load()["relaxed_conflicts"] is False and C.load_batch()["relaxed_conflicts"] is False and C.load_ehbr()["relaxed_conflicts"] is True
