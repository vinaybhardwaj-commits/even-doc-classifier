"""Orchestrator MAJOR: outside hospitals'/labs' own patient ids are not Even UHIDs."""
import pytest
from helpers import *
from classifier.resolver import config as C, evidence as E

OUT = "Credent Diagnostics"
YES = lambda ev, c: {"verdict": "same", "candidate": c[0]["id"], "reason": ""}


def outside(uhid="UHID-999999", name="Ramesh Kumar", age_sex="45/M", date="2026-07-12", hospital=OUT, **k):
    return idrow(uhid=uhid, name=name, age_sex=age_sex, date=date, hospital=hospital, **k)


def anchored(n=2): return [(f"a{i}", "fold", idrow(sha=f"a{i}", ip="IP-1234", date="2026-07-12")) for i in range(n)]


@pytest.mark.parametrize("hosp", [OUT, "Aster CMI Hospital", "CK Birla Hospital", "Aarthi Scans", "Some Other Clinic"])
@pytest.mark.parametrize("who", [("UHID-100001", "Ramesh Kumar", "45/M"), ("UHID-100001", "Lakshmi Devi", "60/F"), ("UHID-200002", "Ramesh Kumar", "45/M")])
def test_outside_id_equal_to_real_even_uhid_never_links(hosp, who):
    u, n, a = who
    r = resolve([("f", "solo", outside(uhid=u, name=n, age_sex=a, hospital=hosp))])[0]["f"]
    assert r["status"] == "unresolved" and r["patient_uhid"] is None
    assert "external_id" in r["flags"] and "outside_document" in r["flags"]
    assert not r["rung_verdicts"]["R1"]["linked"]


def test_outside_id_is_not_a_confusable_candidate_either():
    r = resolve([("f", "solo", outside(uhid="UHID-100601"))])[0]["f"]
    assert r["status"] == "unresolved" and r["rung_verdicts"]["R2"]["anchor"] is False and r["rung_verdicts"]["R2"]["reason"] == "no_anchor"


def test_outside_ip_number_not_an_anchor():
    r = resolve([("f", "solo", outside(uhid="", ip="IP-1234"))])[0]["f"]
    assert r["status"] == "unresolved"


def test_evidence_carries_issuer_and_external_ids():
    ev = E.build(outside())
    assert ev["uhids"] == [] and ev["uhid_raw"] == [] and ev["external_ids"] == ["UHID-999999"] and ev["outside"] and ev["page_issuer"] == {0: "other_institution"}
    ev = E.build(idrow())
    assert ev["uhids"] == ["UHID-100001"] and not ev["outside"] and ev["external_ids"] == []


def test_file_with_even_page_and_outside_page_links_on_the_even_anchor():
    p1 = idrow()["pages"][0]
    p2 = {"page": 2, "uhid": "UHID-777777", "ip_number": "", "patient_name": "Ramesh Kumar", "age_sex": "45/M", "hospital": OUT, "document_date": ""}
    r = resolve([("f", "solo", idrow(pages=[p1, p2]))])[0]["f"]
    assert r["status"] == "linked" and r["patient_uhid"] == "UHID-100001" and "mixed_pages" not in r["flags"] and "external_id" in r["flags"]


def test_outside_page_one_even_anchor_later():
    p1 = {"page": 1, "uhid": "UHID-777777", "ip_number": "", "patient_name": "Ramesh Kumar", "age_sex": "45/M", "hospital": OUT, "document_date": ""}
    p2 = idrow()["pages"][0] | {"page": 2}
    r = resolve([("f", "solo", idrow(pages=[p1, p2], uhid="UHID-777777", hospital=OUT))])[0]["f"]
    assert r["status"] == "linked" and r["patient_uhid"] == "UHID-100001" and r["rung"] == "R2"      # R1 refuses (page-1 issuer), R2 uses the Even page


# ---- outside documents: R4+R5 with folder support ----
def test_outside_links_only_via_r4_r5_with_page_anchored_siblings():
    rows = anchored() + [("o", "fold", outside())]
    got, card = resolve(rows, adjudicate=YES, confirm=YES)
    assert got["o"]["status"] == "linked" and got["o"]["rung"] == "R4+R5" and got["o"]["patient_uhid"] == "UHID-100001"
    assert got["a0"]["rung"] in ("R1", "R2")
    got, _ = resolve(rows, adjudicate=YES)
    assert got["o"]["status"] == "unresolved"                                  # R4 alone never files
    got, _ = resolve(rows)
    assert got["o"]["status"] == "unresolved"                                  # no hooks: R6


def test_outside_no_siblings_never_reaches_r4():
    def boom(ev, c): raise AssertionError("R4 must not see an outside document without folder support")
    r = resolve([("o", "solo", outside())], adjudicate=boom, confirm=boom)[0]["o"]
    assert r["status"] == "unresolved"
    r = resolve([("o", "", outside())], adjudicate=boom, confirm=boom)[0]["o"]
    assert r["status"] == "unresolved"


@pytest.mark.parametrize("kw", [dict(date=""), dict(age_sex=""), dict(age_sex="45/F"), dict(age_sex="12/M"), dict(name="Sunil Nair"), dict(name="Ramesh"), dict(date="2024-01-01")])
def test_outside_needs_name_age_sex_date_all_agreeing(kw):
    called = []
    def adj(ev, c): called.append(1); return YES(ev, c)
    rows = anchored() + [("o", "fold", outside(**kw))]
    got, _ = resolve(rows, adjudicate=adj, confirm=adj)
    assert got["o"]["status"] == "unresolved" and not called


def test_outside_in_mixed_folder_never_links():
    rows = anchored() + [("m", "fold", idrow(uhid="UHID-200002", name="Lakshmi Devi", age_sex="60/F", sha="m")), ("o", "fold", outside())]
    got, card = resolve(rows, adjudicate=YES, confirm=YES)
    assert card["fold"]["mixed_folders"] == 1 and got["o"]["status"] == "unresolved"


def test_outside_sibling_patient_must_be_the_named_one():
    rows = [(f"b{i}", "fold", idrow(uhid="UHID-200002", name="Lakshmi Devi", age_sex="60/F", ip="IP-55", date="2026-08-02", sha=f"b{i}")) for i in range(2)] + [("o", "fold", outside())]
    got, _ = resolve(rows, adjudicate=YES, confirm=YES)
    assert got["o"]["status"] == "unresolved"                                  # folder patient is Lakshmi; name/age/sex say Ramesh


def test_r4_pack_marks_outside_document_without_external_id():
    seen = []
    def adj(e, c): seen.append(e); return YES(e, c)
    resolve(anchored() + [("o", "fold", outside())], adjudicate=adj, confirm=adj)
    assert seen[0]["outside_document"] is True and "999999" not in str(seen[0])


# ---- unknown issuer ----
def test_page_without_printed_institution_is_not_an_anchor_by_default():
    r = resolve([("f", "solo", idrow(hospital=""))])[0]["f"]
    assert r["status"] == "unresolved"
    r = resolve([("f", "solo", idrow(hospital=""))], C.load(unknown_issuer_is_even=True))[0]["f"]
    assert r["status"] == "linked"


def test_unknown_page_joins_even_page_of_same_file():
    p1 = idrow()["pages"][0]
    p2 = dict(p1, page=2, hospital="", uhid="UHID-100001")
    r = resolve([("f", "solo", idrow(pages=[p1, p2]))])[0]["f"]
    assert r["status"] == "linked"


def test_r1_rejected_when_uhid_not_even_issued():
    r = resolve([("f", "solo", idrow(hospital=""))])[0]["f"]
    assert r["rung_verdicts"]["R1"]["reason"] in ("external_issuer", "outside_record")


# ---- addendum: explicit issuer field, outside-report date window ----
def with_issuer(row, issuer):
    return dict(row, pages=[dict(p, issuer=issuer) for p in row["pages"]], issuer=issuer)


def test_issuer_field_values_and_override():
    assert E.page_issuer({"hospital": HOSP}) == "even" and E.page_issuer({"hospital": OUT}) == "other_institution" and E.page_issuer({}) == "unknown"
    assert E.page_issuer({"hospital": "", "issuer": "even"}) == "even"
    assert E.page_issuer({"hospital": HOSP, "issuer": "other_institution"}) == "other_institution"
    assert E.page_issuer({"hospital": OUT, "issuer": "even"}) == "other_institution"          # contradiction fails closed
    assert E.page_issuer({"hospital": HOSP, "issuer": "garbage"}) == "even"


def test_outside_mr_number_equal_to_unrelated_even_uhid_does_not_link():
    # MR number printed by the lab happens to be Lakshmi Devi's Even UHID; report is for someone else.
    for issuer in ("other_institution", "unknown", None):
        row = outside(uhid="UHID-200002", name="Sunil Nair", age_sex="33/M", date="2026-08-02")
        if issuer: row = with_issuer(row, issuer)
        r = resolve([("f", "solo", row)])[0]["f"]
        assert r["status"] == "unresolved" and r["patient_uhid"] is None, issuer
    # even with a folder of Lakshmi's own files and agreeing models, a different name/sex never links her
    rows = [(f"b{i}", "fold", idrow(uhid="UHID-200002", name="Lakshmi Devi", age_sex="60/F", ip="IP-55", date="2026-08-02", sha=f"b{i}")) for i in range(2)]
    rows.append(("o", "fold", with_issuer(outside(uhid="UHID-200002", name="Sunil Nair", age_sex="33/M", date="2026-08-02"), "other_institution")))
    got, _ = resolve(rows, adjudicate=YES, confirm=YES)
    assert got["o"]["status"] == "unresolved"


def test_even_issuer_label_without_even_hospital_is_not_enough_when_unknown_blocked():
    row = with_issuer(idrow(hospital=""), "even")                 # reader says Even sticker, no hospital text
    assert resolve([("f", "solo", row)])[0]["f"]["status"] == "linked"
    row = with_issuer(idrow(hospital=""), "unknown")
    assert resolve([("f", "solo", row)])[0]["f"]["status"] == "unresolved"


@pytest.mark.parametrize("date,ok", [("2026-05-11", True), ("2026-05-10", False), ("2026-08-13", True), ("2026-08-14", False), ("2026-07-12", True)])
def test_outside_report_date_window_60_before_30_after(date, ok):
    rows = anchored() + [("o", "fold", outside(date=date))]
    got, _ = resolve(rows, adjudicate=YES, confirm=YES)
    assert (got["o"]["status"] == "linked") is ok, (date, got["o"]["rung_verdicts"].get("R4"))


def test_even_documents_keep_the_narrow_date_window():
    for date, ok in (("2026-07-09", True), ("2026-07-08", False), ("2026-07-15", True), ("2026-07-16", False)):
        r = resolve([("f", "solo", idrow(date=date))])[0]["f"]
        assert r["admission_match_by"] == ("date_window" if ok else "none"), date
    r = resolve([("f", "solo", idrow(date="2026-06-01"))])[0]["f"]        # 39 days before: Even docs get no pre-admission allowance
    assert r["admission_match_by"] == "none"


def test_outside_window_is_configurable():
    rows = anchored() + [("o", "fold", outside(date="2026-05-10"))]
    got, _ = resolve(rows, C.load(outside_days_before_admission=61), adjudicate=YES, confirm=YES)
    assert got["o"]["status"] == "linked"


def test_outside_link_never_rests_on_the_number():
    # same outside document, number removed or changed: verdict identical
    base = anchored()
    for u in ("", "UHID-999999", "UHID-100001", "UHID-100601"):
        got, _ = resolve(base + [("o", "fold", outside(uhid=u))], adjudicate=YES, confirm=YES)
        assert got["o"]["status"] == "linked" and got["o"]["rung"] == "R4+R5", u
        assert all("uhid" not in e.split(":")[0] for e in got["o"]["evidence"][1:] if "exact" in e), u
