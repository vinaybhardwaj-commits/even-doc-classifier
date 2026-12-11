"""Clinical ruling: a newborn's pages during the mother's delivery admission belong in the MOTHER's chart. Synthetic data only.
The baby page comes first so the file's row-level identity is the baby's (R1 cannot link off the mother's own page): the ruling is what lets R2 link."""
from helpers import idrow, RC
from classifier.resolver import config as C, ladder as L
from classifier.resolver.registry import Registry
from classifier.resolver import folder_anchor as FA
from test_altius import _reg as _altius_reg, _pg, _multi, HOSP, BR
import helpers


def _run_altius(pages, **over):
    cfg = C.load_ehbr(**over)
    recs, _ = L.Resolver(_altius_reg(), cfg).resolve([{"file": "f", "batch": "", "row": _multi(pages)}])
    return recs[0]


MOTHER = _pg(1, "AH2122-000417", "Meena Sample", age_sex="41/F", date="2022-02-10")
DELIVERY = _pg(3, "AH2122-000417", "Meena Sample", age_sex="41/F", date="2022-02-12")


def baby(name="Baby of Meena Sample", age="2d/M", date="2022-02-11", uhid="AH2122-000417"):
    return _pg(2, uhid, name, age_sex=age, date=date)


def test_newborn_page_in_delivery_admission_links_with_mother_and_is_flagged():
    r = _run_altius([baby(), MOTHER, DELIVERY])
    assert r["status"] == "linked" and r["patient_uhid"] == "AH2122/000417" and "newborn_in_mother_chart" in r["flags"]
    off = _run_altius([baby(), MOTHER, DELIVERY], newborn_in_mother_chart=False)
    assert off["status"] == "unresolved"                         # without the ruling the baby page blocks (what moves to linked)


def test_baby_bo_and_baby_forms():
    for name in ("B/O Meena Sample", "Baby of Meena Sample", "BABY OF MEENA SAMPLE"):
        assert _run_altius([baby(name), MOTHER, DELIVERY])["status"] == "linked", name


def test_baby_page_outside_the_admission_still_blocks():
    assert _run_altius([baby(date="2022-04-20"), MOTHER, DELIVERY])["status"] == "unresolved"       # dated after the file's admission


def test_seven_month_old_without_date_still_blocks():
    assert _run_altius([baby(age="7m/Male", date=""), MOTHER, DELIVERY])["status"] == "unresolved"


def test_undated_baby_page_needs_age_within_28_days():
    assert _run_altius([baby(age="10 days/F", date=""), MOTHER, DELIVERY])["status"] == "linked"
    assert _run_altius([baby(age="40 days/F", date=""), MOTHER, DELIVERY])["status"] == "unresolved"
    assert _run_altius([baby(age="2m/F", date=""), MOTHER, DELIVERY])["status"] == "unresolved"


def test_parent_name_must_agree_with_the_mother_two_tokens():
    assert _run_altius([baby("Baby of Latha Example"), MOTHER, DELIVERY])["status"] == "unresolved"
    assert _run_altius([baby("Baby of Meena"), MOTHER, DELIVERY])["status"] == "unresolved"          # one token
    assert _run_altius([baby("Baby girl"), MOTHER, DELIVERY])["status"] == "unresolved"             # no parent named


def test_kx_mother_uses_her_admission_window_not_the_file_dates():
    reg = Registry([{"individual_id": "k1", "kx_uhid": "UHID-400004", "old_kx_uhids": "", "name": "Priya Rao", "gender": "F", "age": "28", "hospital_uid": helpers.RC}],
                   [{"uhid": "UHID-400004", "encounter_id": "IP-77", "hospital_uid": helpers.RC, "visit_type": "IP", "visit_date": "2026-09-01", "discharge_date": "2026-09-04"}])
    def go(date, name="Baby of Priya Rao"):
        p = lambda n, nm, a, d: {"page": n, "uhid": "UHID-400004", "ip_number": "", "patient_name": nm, "age_sex": a, "hospital": helpers.HOSP, "document_date": d}
        pages = [p(2, name, "1d/F", date), p(1, "Priya Rao", "28/F", "2026-09-02")]
        row = idrow(uhid="UHID-400004", name=name, age_sex="1d/F", date=date, pages=pages, sha="k")        # best page = the baby page
        recs, _ = L.Resolver(reg, C.load_batch()).resolve([{"file": "k", "batch": "", "row": row}])
        return recs[0]
    ok = go("2026-09-03")
    assert ok["status"] == "linked" and ok["individual_id"] == "k1" and "newborn_in_mother_chart" in ok["flags"]
    assert go("2026-09-20")["status"] == "unresolved"                                       # outside her admission
    assert go("2026-09-03", "Baby of Latha Rao")["status"] == "unresolved"                  # another mother's baby


def test_the_reviewed_default_profile_is_unchanged():
    assert C.load()["newborn_in_mother_chart"] is False
    assert C.PROFILES["batch"]["newborn_in_mother_chart"] and C.PROFILES["ehbr"]["newborn_in_mother_chart"] and not C.PROFILES["reviewed"]


def test_path_b_lets_the_newborn_page_through_and_flags_it():
    reg = _altius_reg()
    def go(page):
        r = _multi([page, MOTHER, DELIVERY])
        recs = FA.link_b([{"file": "x", "sha256": "m", "batch": "AH2122-000417"}], {"m": r}, reg)
        return recs[0]
    ok = go(baby())
    assert ok["status"] == "linked" and "newborn_in_mother_chart" in ok["flags"]
    assert go(baby(age="7m/Male", date="2022-04-20"))["status"] == "unlinked"            # the 7-month-old still blocks
