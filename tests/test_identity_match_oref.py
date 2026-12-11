"""Adversarial tests for classifier/identity (refuter, Opus). Synthetic identities only.
Strict xfail = defect confirmed in builder commit 6758db6."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest
from classifier.identity import normalize as N, match as M, family as F

RC = "vZmEPseTKP3vS3DrZzrv"


# ---- B1: relationship markers stripped -> relative's record accepts the page ----
@pytest.mark.xfail(strict=True, reason="B1: 'B/O <mother>' tokens equal mother's name; newborn page links to mother")
def test_baby_of_page_does_not_link_to_mother():
    s = M.RowsSource([{"id": "m1", "kx_uhid": "UHID-8001", "name": "Test Mother"}])
    d = M.decide({"uhid": "UHID-8001", "patient_name": "B/O Test Mother", "hospital": "Even Hospital"}, s)
    assert d.status == "unlinked"


@pytest.mark.xfail(strict=True, reason="B1: 'Baby of X' == 'X' after honorific stripping")
def test_baby_of_name_not_equal_mother():
    assert not N.name_agrees("Baby of Test Mother", "Test Mother")


@pytest.mark.xfail(strict=True, reason="B1: 'A S/O B' agrees with B's record (relative's name becomes patient tokens)")
def test_son_of_page_does_not_match_father():
    assert not N.name_agrees("Kid Sample S/O Test Father", "Test Father")


@pytest.mark.xfail(strict=True, reason="B1: 'A W/O B' agrees with B's record")
def test_wife_of_page_does_not_match_husband():
    assert not N.name_agrees("Fake Wife W/O Dummy Husband", "Dummy Husband")


# ---- M1: 'ehin' substring test makes any address with 'behind' an EHIN page ----
@pytest.mark.xfail(strict=True, reason="M1: 'behind' contains 'ehin' -> outside lab mapped to EHIN")
def test_behind_is_not_even_indiranagar():
    assert N.normalize_hospital("City Diagnostics, behind Bus Stand")[0] == ""


@pytest.mark.xfail(strict=True, reason="M1: outside lab bypasses outside_record and is matched to an Even patient")
def test_outside_lab_behind_address_is_outside_record():
    s = M.RowsSource([{"id": "x1", "kx_uhid": "UHID-4242", "name": "Test Person"}])
    d = M.decide({"uhid": "4242", "patient_name": "Test Person", "hospital": "Sample Labs, behind Temple"}, s)
    assert d.status == "unlinked" and d.reason == "outside_record"


# ---- M2: rows without a recognised id column collapse -> ambiguity bypassed ----
@pytest.mark.xfail(strict=True, reason="M2: two individuals, same kx_uhid, no 'id'/'individual_id' column -> linked")
def test_duplicate_uhid_without_id_is_ambiguous():
    s = M.RowsSource([{"individual_uid": "a", "kx_uhid": "UHID-7007", "name": "Other Person"},
                      {"individual_uid": "b", "kx_uhid": "UHID-7007", "name": "Same Name"}])
    d = M.decide({"uhid": "UHID-7007", "patient_name": "Same Name"}, s)
    assert d.status == "unlinked" and d.reason == "uhid_ambiguous"


@pytest.mark.xfail(strict=True, reason="M2: a link with empty individual_id is produced")
def test_linked_requires_individual_id():
    s = M.RowsSource([{"kx_uhid": "UHID-7008", "name": "Same Name"}])
    d = M.decide({"uhid": "UHID-7008", "patient_name": "Same Name"}, s)
    assert d.status == "unlinked" or d.individual_id


# ---- M3: per-page conflicts never reach the decision ----
def test_flag_pages_detects_second_patient():  # the helper itself works
    assert F.flag_pages([{"uhid": "UHID-1", "patient_name": "Test Alpha"},
                         {"uhid": "UHID-2", "patient_name": "Dummy Beta"}]) == [1]


@pytest.mark.xfail(strict=True, reason="M3: decide() has no per-page input; a mixed-patient file links whole")
def test_decide_accepts_page_identities():
    import inspect
    assert "pages" in inspect.signature(M.decide).parameters


# ---- m1: admission dates not enforced on some paths ----
def _adm_src(adm_date):
    return M.RowsSource([{"id": "p1", "kx_uhid": "UHID-9001", "name": "Test Person"}], [],
                        [{"encounter_id": "IP-5", "uhid": "UHID-9001", "hospital_uid": RC, "admission_date_time": adm_date}])


@pytest.mark.xfail(strict=True, reason="m1: IP matched although admission row has no date and doc is dated years earlier")
def test_ip_match_without_admission_date_not_matched():
    d = M.decide({"uhid": "UHID-9001", "patient_name": "Test Person", "ip_number": "IP-5",
                  "document_date": "2020-01-01", "hospital": "Even Hospital"}, _adm_src(""))
    assert d.admission != "matched"


def test_date_outside_known_admission_with_ip_fails_closed():
    d = M.decide({"uhid": "UHID-9001", "patient_name": "Test Person", "ip_number": "IP-5",
                  "document_date": "2026-01-01", "hospital": "Even Hospital"}, _adm_src("2026-07-01"))
    assert d.status == "unlinked" and d.reason == "admission_date_mismatch"


# ---- things that held up ----
@pytest.mark.parametrize("page,rec", [("Ravi", "Ravi Kumar"), ("R K", "Ravi Kumar"), ("Kumar Ravi Test", "Kumar Ravi Sample")])
def test_weak_names_rejected(page, rec):
    assert not N.name_agrees(page, rec)


def test_seven_is_not_even():
    assert N.normalize_hospital("Seven Hills Hospital")[0] == ""


def test_old_uhid_shared_with_current_is_ambiguous():
    s = M.RowsSource([{"id": "a", "kx_uhid": "UHID-1", "name": "Test Person"},
                      {"id": "b", "kx_uhid": "UHID-2", "old_kx_uhids": "{UHID-1}", "name": "Test Person"}])
    assert M.decide({"uhid": "UHID-1", "patient_name": "Test Person"}, s).reason == "uhid_ambiguous"


def test_ip_same_number_two_hospitals_fails_closed():
    s = M.RowsSource([{"id": "a", "kx_uhid": "UHID-1", "name": "Test Person"}], [],
                     [{"encounter_id": "IP-55", "uhid": "UHID-1", "hospital_uid": RC, "admission_date_time": "2026-07-01"},
                      {"encounter_id": "IP-55", "uhid": "UHID-1", "hospital_uid": "qVRaCiMTi0yfVVbFvxnd", "admission_date_time": "2026-07-01"}])
    assert M.decide({"uhid": "UHID-1", "patient_name": "Test Person", "ip_number": "IP-55"}, s).status == "unlinked"
