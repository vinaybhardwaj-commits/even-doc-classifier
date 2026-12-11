"""Refuter repros (synthetic): each asserts the SAFE outcome."""
from classifier.resolver import config as C
from test_altius import _both, _pg as _pg0


def _pg(*a, hospital=None, **k):
    p = _pg0(*a, **k)
    if hospital: p["hospital"] = hospital
    return p
from test_folder_anchor import run, row, F1, _reg as _regB
from classifier.resolver.registry import Registry
from classifier.resolver import folder_anchor as FA

def test_F1_relationship_first_name_disables_name_clash():
    # real-data shape: page1 'X W/O Y', page2 an unrelated 7-month-old boy, no UHID on that page
    _, relaxed = _both([_pg(1, "AH2122-000417", "Mrs. Meena Sample W/O Mr. Some Husband"), _pg(2, "", "Karthik Demo", age_sex="7m/Male"),
                        _pg(3, "AH2122-000417", "Meena Sample")])
    assert relaxed["status"] != "linked"

def test_F2_unregistered_wellformed_AH_of_other_person_is_called_misread():
    # page 2: a different well-formed AH number (not in registry), different name sharing a token, different sex/age
    _, relaxed = _both([_pg(1, "AH2122-000417", "Meena Sample"), _pg(2, "AH2223-002116", "Suresh Sample", age_sex="37/M")])
    assert relaxed["status"] != "linked"

def test_F3_pathB_links_on_one_agreeing_name_despite_second_patient_page():
    pages = [{"page": 1, "uhid": "", "ip_number": "", "patient_name": "Meena Sample", "age_sex": "41/F", "hospital": "Altius Hospitals", "document_date": "2022-02-10"},
             {"page": 2, "uhid": "", "ip_number": "", "patient_name": "Syed Hussain", "age_sex": "7m/Male", "hospital": "Altius Hospitals", "document_date": "2022-02-11"}]
    r = row("Meena Sample", "41/F", sha="x"); r["pages"] = pages
    out = run([("x", F1, r)])
    assert out["x"]["status"] != "linked", out["x"]

def test_F4_pathB_overrides_A_mixed_identity():
    a = [{"file": "x", "status": "unresolved", "reasons": ["R1:mixed_identity"], "flags": ["mixed_pages"], "individual_id": None}]
    b = [{"file": "x", "status": "linked", "individual_id": "p1", "patient_uhid": "AH2122/000417", "rung": "B-name", "flags": [], "sha256": "s"}]
    final, _ = FA.combine(a, b)
    assert final[0]["status"] != "linked"


def test_F5_outside_report_of_another_person_blocks_the_relaxed_rule():
    for name, age_sex in (("Suresh Nair", "76/M"), ("Anita Nair", "13/F")):
        out = _both([_pg(1, "AH2122-000417", "Meena Sample"), _pg(2, "", name, age_sex=age_sex, hospital="Sunrise Diagnostics Pvt Ltd")])
        assert out[1]["status"] != "linked", (name, out[1])
    _, ok = _both([_pg(1, "AH2122-000417", "Meena Sample"), _pg(2, "", "Meena S", age_sex="41/F", hospital="Sunrise Diagnostics Pvt Ltd")])
    assert ok["status"] == "linked"
