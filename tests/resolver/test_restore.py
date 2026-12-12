"""Restore rules (Opus v7 drop audit): each rule restores the folder's patient only when all its conditions hold. Synthetic fixtures."""
from helpers import HOSP, reg as _reg
from classifier.resolver import restore as RS, evidence as E, doclevel as DL, config as C
from classifier.identity import normalize as N

PATH = "X/IP FILES/100001/IP 5/a.pdf"      # folder patient = i1 Ramesh Kumar, 45 M


def ev(uhid="", name="Ramesh Kumar", age_sex="45/M", hosp=HOSP, ext=None):
    p = {"page": 1, "uhid": uhid, "ip_number": "", "patient_name": name, "age_sex": age_sex, "hospital": hosp, "document_date": ""}
    return E.build({"sha256": "s", "pages": [p], **{k: p[k] for k in ("uhid", "patient_name", "age_sex", "hospital")}})


def dec(reason, **kw):
    rg = _reg(); return RS.decide(reason, ev(**kw), RS.folder_individual(PATH, rg), rg)


def test_folder_uhid_from_path():
    assert RS.folder_uhid(PATH) == "100001" and RS.folder_uhid("A/ENDOSCOPY REPORTS/14708_07_26.pdf") == "14708" and RS.folder_uhid("A/B/c.pdf") is None
    assert RS.folder_individual(PATH, _reg())["individual_id"] == "i1" and RS.folder_individual("X/IP FILES/999999/IP 5/a.pdf", _reg()) is None


def test_confusable_and_edit_helpers():
    assert RS.conf_edit1("100001", "100081") and not RS.conf_edit1("100001", "100021") and not RS.conf_edit1("100001", "100881")
    assert RS.lev_le1("100001", "10001") and RS.lev_le1("100001", "100002") and not RS.lev_le1("100001", "100022")


def test_other_registered_uhid_restores_on_one_confusable_slip_with_name_age_sex():
    # page prints 100081 (registered to Suresh Gowda); name/age/sex are the folder patient's
    assert dec("other_registered_uhid", uhid="UHID-100081") == "other_registered_uhid"
    assert dec("other_registered_uhid", uhid="UHID-100081", age_sex="52/M") is None          # age 7 y off
    assert dec("other_registered_uhid", uhid="UHID-100081", age_sex="45/F") is None          # sex differs
    assert dec("other_registered_uhid", uhid="UHID-100081", name="Suresh Gowda") is None     # the other registrant's own name
    assert dec("other_registered_uhid", uhid="UHID-200002") is None                          # not a 1-digit slip


def test_external_issuer_false_flag_restores_only_with_equal_digits_name_and_no_outside_institution():
    assert dec("external_issuer", uhid="100001", hosp="") == "external_issuer"
    assert dec("external_issuer", uhid="100001", hosp="Apollo Hospital, Mysore") is None
    assert dec("external_issuer", uhid="100002", hosp="") is None
    assert dec("external_issuer", uhid="100001", hosp="", name="Lakshmi Devi") is None


def test_hyphenated_and_uhd_uhids_are_normalised():
    assert N.normalize_uhid("UHD-186270") == "UHID-186270" and N.normalize_uhid("24-933") == "UHID-24933" and N.normalize_uhid("12-34") is None


def test_no_uhid_restores_on_folder_name_age_sex_all_agreeing():
    assert dec("no_uhid") == "no_uhid"
    assert dec("no_uhid", age_sex="") is None and dec("no_uhid", age_sex="45") is None        # age or sex missing -> review
    assert dec("no_uhid", age_sex="45/F") is None and dec("no_uhid", name="Lakshmi Devi") is None


def test_name_mismatch_restores_on_uhid_exact_or_one_edit_sex_and_token_overlap():
    assert dec("name_mismatch", uhid="UHID-100001", name="Ramesh Kumr") == "name_mismatch"      # one-edit spelling
    assert dec("name_mismatch", uhid="UHID-100002", name="Ramesh Kumar") == "name_mismatch"     # UHID 1 edit
    assert dec("name_mismatch", uhid="UHID-100022", name="Ramesh Kumar") is None                # 2 edits
    assert dec("name_mismatch", uhid="UHID-100001", name="Ramesh Kumar", age_sex="70/M") is None  # age conflict alone -> review
    assert dec("name_mismatch", uhid="UHID-100001", name="Ramesh Kumar", age_sex="45/F") is None
    assert dec("name_mismatch", uhid="UHID-100001", name="Suresh Nair") is None


def test_folder_only_restores_on_two_agreeing_name_tokens():
    assert dec("folder_only_name_disagrees", name="Ramesh Kumar Gowda") == "folder_only"
    assert dec("folder_only_name_disagrees", name="Ramesh") is None                            # first name only -> review


def test_restore_profile_is_on_for_batch_only():
    assert C.load_profile("batch")["restore_rules"] is True and not C.load_profile("ehbr").get("restore_rules")


def test_folder_only_is_not_restored_on_a_sex_or_age_mismatch():
    assert dec("folder_only_name_disagrees", name="Ramesh Kumar Gowda", age_sex="45/M") == "folder_only"
    assert dec("folder_only_name_disagrees", name="Ramesh Kumar Gowda", age_sex="45/F") is None
    assert dec("folder_only_name_disagrees", name="Ramesh Kumar Gowda", age_sex="70/M") is None
