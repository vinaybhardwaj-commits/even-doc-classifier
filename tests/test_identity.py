"""Identity matching tests. Synthetic identities only."""
import os, sys, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest
from classifier.identity import normalize as N, match as M, family as F, extract as E

RC, BR, IN = "vZmEPseTKP3vS3DrZzrv", "F8jrPHlVTWsvNtB1Iz0k", "qVRaCiMTi0yfVVbFvxnd"


def src():
    inds = [
        {"individual_id": "i1", "kx_uhid": "UHID-1001", "old_kx_uhids": ["UHID-0999"], "name": "Test Alpha Kumar"},
        {"individual_id": "i2", "kx_uhid": "AH5002", "old_kx_uhids": [], "name": "Sample Beta"},
        {"individual_id": "i3", "kx_uhid": "UHID-3003", "old_kx_uhids": [], "name": "Dummy Gamma"},
        {"individual_id": "i4", "kx_uhid": "UHID-3003", "old_kx_uhids": [], "name": "Dummy Gamma"},
        {"individual_id": "i5", "kx_uhid": "UHID-5005", "old_kx_uhids": [], "name": ""},
    ]
    regs = [{"uhid": "UHID-5005", "patient_name": "Fake Epsilon", "gender": "F", "age": "30", "hospital_uid": RC},
            {"uhid": "UHID-1001", "patient_name": "Test Alpha Kumar", "gender": "M", "age": "40 Y", "hospital_uid": RC}]
    adms = [
        {"encounter_id": "IP-1234", "uhid": "UHID-1001", "hospital_uid": RC, "admission_date_time": "2026-07-10T09:00:00", "discharge_date": "2026-07-14"},
        {"encounter_id": "IPNO-77", "uhid": "UHID-1001", "hospital_uid": BR, "admission_date_time": "2026-08-01T09:00:00", "discharge_date": ""},
        {"encounter_id": "ER-9", "uhid": "UHID-1001", "hospital_uid": RC, "admission_date_time": "2026-09-01T09:00:00", "discharge_date": "2026-09-02"},
        {"encounter_id": "ADM2627/000401", "uhid": "AH5002", "hospital_uid": RC, "admission_date_time": "2026-10-01", "discharge_date": "2026-10-03"},
    ]
    return M.RowsSource(inds, regs, adms)


def ident(**k):
    d = {"uhid": "UHID-1001", "ip_number": "", "patient_name": "Test Alpha Kumar", "age_sex": "40/M",
         "hospital": "Even Hospitals Race Course Road", "document_date": ""}
    d.update(k); return d


# ---- normalize ----
@pytest.mark.parametrize("raw,want", [
    ("12345", "UHID-12345"), ("uhid-12345", "UHID-12345"), ("UHID 12345", "UHID-12345"), ("UHID:12O45", "UHID-12045"),
    ("ah12345", "AH12345"), ("AH 123 45", "AH12345"), ("", None), ("UHID-", None), ("abc", None), ("UHID-12A45", None), (None, None)])
def test_uhid(raw, want): assert N.normalize_uhid(raw) == want


def test_uhid_O_only_in_digit_run():
    assert N.normalize_uhid("UHID-OO7") == "UHID-007"
    assert N.normalize_uhid("AHO1") == "AHO1"  # AH kept verbatim


@pytest.mark.parametrize("raw,uid,want", [
    ("IP-1234", RC, "IP-1234"), ("ip 1234", RC, "IP-1234"), ("ER-99", RC, "ER-99"), ("IPNO-5", BR, "IPNO-5"),
    ("ERN-5", BR, "ERN-5"), ("IP-5", BR, "IPNO-5"), ("IPNO-5", RC, "IP-5"), ("1234", RC, "IP-1234"), ("0042", BR, "IPNO-42"),
    ("ADM2627/000401", RC, "ADM2627/000401"), ("adm2627 / 000401", "", "ADM2627/000401"), ("xyz", RC, None), ("", RC, None)])
def test_ip(raw, uid, want): assert N.normalize_ip(raw, uid) == want


def test_ip_uid(): assert N.ip_uid("IP-1234") == "IP1234"


@pytest.mark.parametrize("raw,uid", [
    ("Even Hospitals Race Course Road", RC), ("Even", RC), ("EVEN HOSPITAL", RC), ("Even Hospital, RCR", RC), ("EHRC", RC),
    ("Even Hospital Brigade Road", BR), ("EHBR", BR), ("Even Hospitals Indiranagar", IN), ("", ""),
    ("Metropolis Labs", ""), ("Apollo Diagnostics", "")])
def test_hospital(raw, uid): assert N.normalize_hospital(raw)[0] == uid


@pytest.mark.parametrize("a,b,ok", [
    ("Mr. Test Alpha Kumar", "TEST ALPHA KUMAR", True), ("Kumar Test Alpha", "Test Alpha Kumar", True),
    ("T Alpha Kumar", "Test Alpha Kumar", True), ("Test A Kumar", "Test Alpha Kumar", True), ("Test Kumar", "Test Alpha Kumar", True),
    ("Test", "Test Alpha Kumar", False), ("Test Alpha", "Test Beta", False), ("A B", "Alpha Beta", False),
    ("Mrs Sample Beta", "Sample Beta", True), ("Baby of Sample Beta", "Sample Beta", False), ("", "Sample", False),
    ("Ramesh", "Ramesha", False), ("Dr. Smt. X Y Z", "X Y Z", False)])
def test_names(a, b, ok): assert N.name_agrees(a, b) is ok


@pytest.mark.parametrize("raw,want", [("45/M", (45, "M")), ("45 Y / Female", (45, "F")), ("3 months F", (0.25, "F")),
                                      ("45yrs M", (45, "M")), ("", (None, None)), ("Male", (None, "M"))])
def test_age_sex(raw, want): assert N.parse_age_sex(raw) == want


# ---- match: every reason code ----
def test_linked_patient_only():
    d = M.decide(ident(), src())
    assert (d.status, d.individual_id, d.admission) == ("linked", "i1", "unknown")


def test_no_uhid():
    assert M.decide(ident(uhid=""), src()).reason == "no_uhid"
    assert M.decide(ident(uhid="garbage"), src()).reason == "no_uhid"


def test_uhid_not_found(): assert M.decide(ident(uhid="UHID-424242"), src()).reason == "uhid_not_found"
def test_uhid_ambiguous(): assert M.decide(ident(uhid="3003", patient_name="Dummy Gamma"), src()).reason == "uhid_ambiguous"
def test_outside_record(): assert M.decide(ident(hospital="Metropolis Labs"), src()).reason == "outside_record"
def test_name_mismatch(): assert M.decide(ident(patient_name="Someone Else"), src()).reason == "name_mismatch"
def test_name_missing(): assert M.decide(ident(patient_name=""), src()).reason == "name_mismatch"
def test_sex_conflict(): assert M.decide(ident(age_sex="40/F"), src()).detail == "sex conflict"
def test_age_conflict(): assert M.decide(ident(age_sex="5/M"), src()).detail == "age conflict"
def test_older_page_age_ok(): assert M.decide(ident(age_sex="44/M"), src()).status == "linked"


# ---- UHID forms and old UHIDs ----
def test_plain_digits_and_lowercase():
    assert M.decide(ident(uhid="1001"), src()).status == "linked"
    assert M.decide(ident(uhid="uhid-1001"), src()).status == "linked"


def test_ah_format():
    d = M.decide(ident(uhid="ah 5002", patient_name="Sample Beta", age_sex="", ), src())
    assert (d.status, d.individual_id) == ("linked", "i2")


def test_old_uhid_resolves():
    assert M.decide(ident(uhid="0999"), src()).individual_id == "i1"


def test_name_from_registry_when_master_blank():
    assert M.decide(ident(uhid="5005", patient_name="Fake Epsilon", age_sex="30/F"), src()).status == "linked"


# ---- admission ----
def test_ip_match():
    d = M.decide(ident(ip_number="IP-1234", document_date="2026-07-12"), src())
    assert (d.status, d.encounter_id, d.admission) == ("linked", "IP-1234", "matched")


def test_ip_not_found(): assert M.decide(ident(ip_number="IP-9999"), src()).reason == "admission_not_found"
def test_ip_wrong_hospital(): assert M.decide(ident(ip_number="IPNO-77"), src()).reason == "admission_not_found"
def test_ip_branch_ebr():
    d = M.decide(ident(ip_number="IP-77", hospital="Even Hospital Brigade Road"), src())
    assert (d.status, d.encounter_id) == ("linked", "IPNO-77")


def test_er_number(): assert M.decide(ident(ip_number="ER-9", document_date="2026-09-01"), src()).encounter_id == "ER-9"
def test_adm_format():
    d = M.decide(ident(uhid="AH5002", patient_name="Sample Beta", age_sex="", ip_number="ADM2627/000401"), src())
    assert d.encounter_id == "ADM2627/000401"


@pytest.mark.parametrize("dt,ok", [("2026-07-09", True), ("2026-07-08", False), ("2026-07-15", True), ("2026-07-16", False), ("2026-07-10", True)])
def test_date_window(dt, ok):
    d = M.decide(ident(ip_number="IP-1234", document_date=dt), src())
    assert (d.status == "linked") is ok
    if not ok: assert d.reason == "admission_date_mismatch"


def test_open_stay_has_no_upper_bound():
    assert M.decide(ident(ip_number="IP-77", hospital="EHBR", document_date="2026-12-01"), src()).status == "linked"


def test_date_only_infers_closed_window():
    d = M.decide(ident(document_date="2026-07-12"), src())
    assert (d.status, d.admission, d.encounter_id) == ("linked", "inferred", "IP-1234")


def test_date_outside_any_admission_leaves_unknown():
    d = M.decide(ident(document_date="2026-03-01"), src())
    assert (d.status, d.admission) == ("linked", "unknown")


def test_no_write_surface():
    assert not any(hasattr(M.RowsSource, n) for n in ("write", "insert", "update", "set"))


def test_rows_from_files(tmp_path):
    p = tmp_path / "i.jsonl"; p.write_text(json.dumps({"individual_id": "x", "kx_uhid": "UHID-7", "old_kx_uhids": "{UHID-6}", "name": "A B"}) + "\n")
    s = M.RowsSource.from_files(str(p))
    assert s.individuals("UHID-6")[0]["individual_id"] == "x"
    csvp = tmp_path / "i.csv"; csvp.write_text("individual_id,kx_uhid,old_kx_uhids,name\ny,UHID-8,\"{UHID-9,UHID-10}\",C D\n")
    assert M.RowsSource.from_files(str(csvp)).individuals("UHID-10")[0]["individual_id"] == "y"


# ---- family ----
def test_families_group_and_unlinked():
    L = lambda i, e: M.Decision("linked", individual_id=i, encounter_id=e)
    fams, un = F.build_families([{"sha256": "a", "decision": L("i1", "IP-1")}, {"sha256": "b", "decision": L("i1", "IP-1")},
                                 {"sha256": "c", "decision": L("i1", "")}, {"sha256": "d", "decision": M.Decision("unlinked", "no_uhid")}])
    assert fams == {("i1", "IP-1"): ["a", "b"], ("i1", ""): ["c"]} and un == [{"sha256": "d", "reason": "no_uhid"}]


def test_flag_pages():
    p = [{"uhid": "UHID-1", "patient_name": "Aa Bb Cc", "ip_number": "IP-1"}, {}, {"uhid": "1"}, {"uhid": "UHID-2"},
         {"patient_name": "Zed Yan"}, {"ip_number": "IP-2"}, {"patient_name": "Aa Bb"}]
    assert F.flag_pages(p) == [3, 4, 5]


# ---- extract ----
def test_extract_all_pages_and_retry():
    calls = []
    replies = iter(["not json", json.dumps({"uhid": "", "patient_name": "A B"}), json.dumps({"uhid": "UHID-5", "patient_name": "A B"}),
                    json.dumps({"uhid": "UHID-9"})])
    def gen(img, prompt): calls.append(prompt); return next(replies)
    r = E.read_identity(lambda n: b"img" if n <= 3 else None, gen, sleep=lambda s: None)
    assert r["uhid"] == "UHID-5" and r["patient_name"] == "A B" and r["pages_read"] == 3 and len(r["pages"]) == 3
    assert F.flag_pages(r["pages"]) == [2]  # page 3 (UHID-9) differs from the first UHID seen


def test_extract_page1_complete_still_reads_all():
    r = E.read_identity(lambda n: b"i" if n < 3 else None, lambda i, p: json.dumps([{"uhid": "UHID-5"}]), sleep=lambda s: None)
    assert r["pages_read"] == 2 and r["uhid"] == "UHID-5"


def test_extract_no_page():
    with pytest.raises(LookupError): E.read_identity(lambda n: None, lambda i, p: "{}")


def test_extract_gives_up():
    with pytest.raises(RuntimeError): E.read_identity(lambda n: b"i", lambda i, p: "", sleep=lambda s: None)


def test_compact_dedupes(tmp_path):
    p = tmp_path / "o.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in [{"sha256": "a", "error": "e"}, {"sha256": "a", "uhid": "1"}, {"sha256": "b", "uhid": "2"}, {"sha256": "b", "error": "e"}]) + "\n")
    E.compact(str(p))
    rows = [json.loads(l) for l in p.read_text().splitlines()]
    assert len(rows) == 2 and all("error" not in r for r in rows)


# ---- refuter fixes ----
@pytest.mark.parametrize("name", ["B/O Test Mother", "Baby of Test Mother", "S/O Test Father", "W/o X Y", "d/o X Y", "C/O X Y",
                                  "Baby Test Mother", "b.o. Test Mother", "Test Kid Son of Test Father"])
def test_relationship_markers(name):
    assert N.has_relationship(name)
    s = M.RowsSource([{"individual_id": "m", "kx_uhid": "UHID-8001", "name": "Test Mother"}])
    assert M.decide({"uhid": "8001", "patient_name": name, "hospital": "Even"}, s).reason == "relationship_name"


def test_relationship_in_record_name():
    s = M.RowsSource([{"individual_id": "m", "kx_uhid": "UHID-8001", "name": "Baby of Test Mother"}])
    assert M.decide({"uhid": "8001", "patient_name": "Test Mother", "hospital": "Even"}, s).reason == "relationship_name"


def test_plain_names_have_no_marker():
    assert not any(N.has_relationship(n) for n in ["Test Alpha Kumar", "Sample Beta", "Dummy Gamma"])


@pytest.mark.parametrize("raw,uid", [("City Labs behind Temple", ""), ("Seven Hills", ""), ("Even Hospital (EHIN)", IN), ("ehin", IN)])
def test_hospital_word_boundary(raw, uid): assert N.normalize_hospital(raw)[0] == uid


@pytest.mark.parametrize("raw,want", [("UHID No 12345", "UHID-12345"), ("UHID: AH123", "AH123"), ("UHID No.: 77", "UHID-77"), ("UHID NO 1O2", "UHID-102")])
def test_uhid_prefix_forms(raw, want): assert N.normalize_uhid(raw) == want


def test_mixed_identity_unlinks_file():
    d = M.decide(ident(), src(), pages=[{"uhid": "UHID-1001", "patient_name": "Test Alpha Kumar"}, {"uhid": "UHID-5005", "patient_name": "Fake Epsilon"}])
    assert (d.status, d.reason) == ("unlinked", "mixed_identity")


def test_older_age_beyond_tolerance_conflicts():
    assert M.decide(ident(age_sex="60/M"), src()).detail == "age conflict"


def test_missing_individual_id_refused():
    with pytest.raises(ValueError): M.RowsSource([{"kx_uhid": "UHID-1", "name": "X Y"}])
