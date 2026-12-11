import pytest
from helpers import *
from classifier.resolver import config as C


def one(row, cfg=None, batch="b1", **hooks):
    recs, card = resolve([("f", batch, row)], cfg, **hooks)
    return recs["f"]


# ---- R1 ----
def test_r1_floor_rule_links_with_ip_admission():
    r = one(idrow(ip="IP-1234", date="2026-07-12"))
    assert (r["status"], r["rung"], r["patient_uhid"], r["individual_id"]) == ("linked", "R1", "UHID-100001", "i1")
    assert (r["admission_ip"], r["admission_match_by"]) == ("IP-1234", "ip_number")
    assert r["rung_verdicts"]["R1"]["linked"] is True


def test_r1_name_mismatch_does_not_link():
    r = one(idrow(name="Totally Different"))
    assert r["status"] == "unresolved" and r["rung"] == "R6" and r["patient_uhid"] is None


def test_exact_uhid_without_name_unresolved():
    r = one(idrow(name=""))
    assert r["status"] == "unresolved"            # floor: name must agree


# ---- R2 ----
def test_r2_misread_uhid_corrected():
    r = one(idrow(uhid="UHID-100601", name="Ramesh Kumar", date="2026-07-12"))   # 0->6 misread
    assert r["status"] == "linked" and r["rung"] == "R2" and r["individual_id"] == "i1"
    assert "uhid_corrected" in r["flags"] and r["rung_verdicts"]["R1"]["linked"] is False


def test_r2_misread_letter_in_uhid():
    r = one(idrow(uhid="UHID-1000O1", name="Ramesh Kumar"))
    assert r["status"] == "linked"                # O->0 is exact; R1 or R2 both fine
    r = one(idrow(uhid="UHID-10B001", name="Ramesh Kumar"))    # B->8: 108001 is not in registry (100081 differs) -> must not link i1/i5 wrongly
    assert r["status"] == "unresolved" or r["patient_uhid"] in ("UHID-100001",)


def test_r2_does_not_link_confusable_uhid_with_other_name():
    r = one(idrow(uhid="UHID-100601", name="Suresh Gowda", age_sex="50/M"))   # 2 ops from i5, name agrees: 12.5 < T_link -> fail closed
    assert r["status"] == "unresolved" and r["patient_uhid"] is None
    r = one(idrow(uhid="UHID-100681", name="Suresh Gowda", age_sex="50/M", date="2026-06-02"))   # 1 op from i5, 2 from i1: name picks i5
    assert r["status"] == "linked" and r["patient_uhid"] == "UHID-100081"


def test_r2_ip_anchor_without_uhid():
    r = one(idrow(uhid="", ip="IP-1234", date="2026-07-12"))
    assert r["status"] == "linked" and r["rung"] == "R2" and r["admission_match_by"] == "ip_number"


def test_name_age_date_never_link_alone():
    r = one(idrow(uhid="", name="Ramesh Kumar", date="2026-07-12"))
    assert r["status"] == "unresolved" and any("no_anchor" in x for x in r["reasons"])


def test_thresholds_in_config():
    row = idrow(uhid="UHID-100601", name="Ramesh Kumar", date="2026-07-12")
    assert one(row)["status"] == "linked"
    assert one(row, C.load(T_link=40.0))["rung_verdicts"]["R2"]["reason"] == "low_score"
    r = one(row, C.load(T_margin=40.0))
    assert r["status"] == "unresolved" and r["rung_verdicts"]["R2"]["reason"] == "low_margin"


def test_weights_in_config():
    row = idrow(uhid="UHID-100601", name="Ramesh Kumar", date="2026-07-12")
    assert one(row, C.load(w={"uhid_confusable_1": 0.0}))["status"] == "unresolved"


def test_score_and_margin_recorded():
    r = one(idrow(uhid="UHID-100601", name="Ramesh Kumar"))
    assert r["score"] >= C.load()["T_link"] and r["margin"] >= C.load()["T_margin"]


def test_hospital_outside_record_blocked():
    r = one(idrow(hospital="Some Other Clinic"))
    assert r["status"] == "unresolved"


def test_mixed_pages_within_file_unresolved():
    pages = [idrow()["pages"][0], {"page": 2, "uhid": "UHID-200002", "ip_number": "", "patient_name": "Lakshmi Devi", "age_sex": "60/F", "hospital": HOSP, "document_date": ""}]
    r = one(idrow(pages=pages))
    assert r["status"] == "unresolved" and "mixed_pages" in r["flags"]


def test_page_uhid_misread_on_later_page_is_not_mixed():
    pages = [idrow()["pages"][0], {"page": 2, "uhid": "UHID-100601", "ip_number": "", "patient_name": "Ramesh Kumar", "age_sex": "45/M", "hospital": HOSP, "document_date": ""}]
    r = one(idrow(pages=pages))
    assert r["status"] == "linked" and "mixed_pages" not in r["flags"]


# ---- relationship markers / baby ----
@pytest.mark.parametrize("name", ["Ramesh Kumar S/O Gopal", "Ramesh Kumar W/O Sita", "Sita D/O Ramesh Kumar", "Ramesh Kumar C/O Anil", "Baby of Ramesh Kumar"])
def test_relationship_never_name_match_for_adult(name):
    r = one(idrow(name=name))
    assert r["status"] == "unresolved" and r["patient_uhid"] != "UHID-100001"


def test_mother_baby_share_uhid_baby_page_links_baby():
    r = one(idrow(uhid="UHID-300003", name="Baby of Priya Rao", age_sex="2 days/F"))
    assert r["status"] == "linked" and r["individual_id"] == "i4"


def test_mother_baby_share_uhid_mother_page_links_mother():
    for age in ("28/F", ""):
        r = one(idrow(uhid="UHID-300003", name="Priya Rao", age_sex=age))
        assert r["status"] == "linked" and r["individual_id"] == "i3", age
    assert r["rung_verdicts"]["R1"]["reason"] == "uhid_ambiguous"


def test_baby_page_never_links_to_mother_when_baby_has_no_record():
    rows = [x for x in registry_rows() if x["individual_id"] != "i4"]
    from classifier.resolver.registry import Registry
    res = L.Resolver(Registry(rows, visit_rows()), C.load())
    recs, _ = res.resolve([{"file": "f", "batch": "b", "row": idrow(uhid="UHID-300003", name="B/O Priya Rao", age_sex="3 days/F")}])
    assert recs[0]["status"] == "unresolved" and recs[0]["patient_uhid"] is None


def test_adult_page_blocked_from_baby_record():
    rows = [x for x in registry_rows() if x["individual_id"] != "i3"]
    from classifier.resolver.registry import Registry
    recs, _ = L.Resolver(Registry(rows, visit_rows()), C.load()).resolve([{"file": "f", "batch": "b", "row": idrow(uhid="UHID-300003", name="Priya Rao", age_sex="28/F")}])
    assert recs[0]["status"] == "unresolved"


# ---- dates ----
def test_date_matches_older_opd_visit():
    r = one(idrow(date="2025-03-05"))
    assert r["status"] == "linked" and r["admission_ip"] is None and r["admission_match_by"] == "visit_date"


def test_date_in_closed_admission_window():
    r = one(idrow(date="2026-07-13"))
    assert (r["admission_ip"], r["admission_match_by"]) == ("IP-1234", "date_window")


def test_date_matching_nothing_is_not_a_reason_to_link_elsewhere():
    r = one(idrow(date="2024-01-01"))
    assert r["status"] == "linked" and r["admission_match_by"] == "none"


def test_ip_with_wrong_date_flagged():
    r = one(idrow(uhid="", ip="IP-1234", date="2026-12-01"))
    assert r["admission_ip"] is None or "ip_date_mismatch" in r["flags"]


# ---- siblings / mixed / misfiled ----
def files_for(batch, rows): return [(f"{batch}-{i}", batch, r) for i, r in enumerate(rows)]


def test_sibling_support_pushes_borderline_over_threshold():
    cfg = C.load(T_link=15.0, w={"sibling_agree": 2.0})
    solo, _ = resolve([("x", "solo", idrow(uhid="UHID-100681", name="Ramesh Kumar", date="2026-07-12"))], cfg)
    assert solo["x"]["status"] == "unresolved"
    rows = files_for("b", [idrow(ip="IP-1234", date="2026-07-12", sha=str(i)) for i in range(2)]) + [("x", "b", idrow(uhid="UHID-100681", name="Ramesh Kumar", date="2026-07-12"))]
    got, card = resolve(rows, cfg)
    assert got["x"]["status"] == "linked" and got["x"]["rung"] == "R2"
    assert any(p.startswith("sibling") for p in got["x"]["evidence"])
    assert card["b"]["mixed_folders"] == 0


def test_mixed_folder_disables_siblings_and_flags():
    cfg = C.load(T_link=15.0)
    rows = files_for("b", [idrow(), idrow(uhid="UHID-200002", name="Lakshmi Devi", age_sex="60/F")]) + [("x", "b", idrow(uhid="UHID-100681", name="Ramesh Kumar", date="2026-07-12"))]
    got, card = resolve(rows, cfg)
    assert got["x"]["status"] == "unresolved" and "mixed_folder" in got["x"]["flags"]
    assert all("mixed_folder" in r["flags"] for r in got.values())
    assert card["b"]["mixed_folders"] == 1


def test_sibling_alone_never_links():
    rows = files_for("b", [idrow(), idrow()]) + [("x", "b", idrow(uhid="", name="", age_sex="", hospital="", date=""))]
    got, _ = resolve(rows)
    assert got["x"]["status"] == "unresolved"


def test_misfiled_page_links_to_page_patient_and_flags():
    rows = files_for("b", [idrow(sha=str(i)) for i in range(4)]) + [("m", "b", idrow(uhid="UHID-200002", name="Lakshmi Devi", age_sex="60/F"))]
    got, card = resolve(rows)
    assert got["m"]["patient_uhid"] == "UHID-200002" and "misfiled_in_folder" in got["m"]["flags"]
    assert "misfiled_in_folder" not in got["b-0"]["flags"]
    assert card["b"]["misfiled_pages"] == 1 and card["b"]["mixed_folders"] == 1


# ---- R3 ----
def test_r3_reread_recovers_unreadable_uhid():
    row = idrow(uhid="", name="Ramesh Kumar", date="2026-07-12")
    calls = []
    def reread(f, pages): calls.append(pages); return {1: {"uhid": "UHID-100001"}}
    r = one(row, reread=reread)
    assert r["status"] == "linked" and r["rung"] == "R3" and calls == [[1]] and "reread" in r["flags"]


def test_r3_skipped_without_hook_and_failed_reread_stays_unresolved():
    row = idrow(uhid="", name="Ramesh Kumar")
    assert one(row)["rung_verdicts"]["R3"]["reason"] == "skipped_no_hook"
    r = one(row, reread=lambda f, p: {1: {}})
    assert r["status"] == "unresolved" and r["rung_verdicts"]["R3"]["linked"] is False


def test_r3_only_named_pages_capped():
    pages = [{"page": i, "uhid": "", "ip_number": "", "patient_name": "", "age_sex": "", "hospital": "", "document_date": ""} for i in range(1, 8)]
    seen = []
    one(idrow(uhid="", name="", pages=pages), reread=lambda f, p: seen.append(p) or {})
    assert seen == [[1, 2, 3]]


# ---- R4 / R5 ----
def ambiguous(): return idrow(uhid="UHID-100001", name="Ramesh", age_sex="45/M", date="")   # exact UHID, one-token name: R1/R2 refuse, R4 may judge


def test_r4_alone_never_links():
    adj = lambda e, c: {"verdict": "same", "candidate": c[0]["uhid"], "reason": "x"}
    r = one(ambiguous(), adjudicate=adj)
    assert r["status"] == "unresolved" and "needs_cross_confirm" in r["reasons"] and r["rung_verdicts"]["R4"]["linked"] is True


def test_r4_r5_agree_links():
    adj = lambda e, c: {"verdict": "same", "candidate": "UHID-100001", "reason": "x"}
    r = one(ambiguous(), adjudicate=adj, confirm=adj)
    assert r["status"] == "linked" and r["rung"] == "R4+R5" and r["patient_uhid"] == "UHID-100001"


@pytest.mark.parametrize("conf", [{"verdict": "different", "candidate": "", "reason": ""}, {"verdict": "cannot_tell", "candidate": "", "reason": ""},
                                  {"verdict": "same", "candidate": "UHID-700007", "reason": ""}])
def test_r5_disagreement_blocks(conf):
    adj = lambda e, c: {"verdict": "same", "candidate": "UHID-100001", "reason": "x"}
    r = one(ambiguous(), adjudicate=adj, confirm=lambda e, c: conf)
    assert r["status"] == "unresolved"


@pytest.mark.parametrize("v", ["different", "cannot_tell"])
def test_r4_negative_verdicts_unresolved(v):
    r = one(ambiguous(), adjudicate=lambda e, c: {"verdict": v, "candidate": "", "reason": ""}, confirm=lambda e, c: pytest.fail("R5 must not run"))
    assert r["status"] == "unresolved"


def test_r4_candidate_outside_top3_rejected():
    r = one(ambiguous(), adjudicate=lambda e, c: {"verdict": "same", "candidate": "UHID-200002", "reason": ""}, confirm=lambda e, c: {"verdict": "same", "candidate": "UHID-200002"})
    assert r["status"] == "unresolved"


def test_r4_gets_top3_registry_rows_and_no_batch_info():
    seen = {}
    def adj(e, c): seen["e"], seen["c"] = e, c; return {"verdict": "cannot_tell"}
    one(ambiguous(), adjudicate=adj)
    assert len(seen["c"]) <= 3 and "names" in seen["c"][0] and "batch" not in str(seen["e"]).lower()


def test_r4_not_called_when_earlier_rung_links():
    one(idrow(), adjudicate=lambda e, c: pytest.fail("no"))


# ---- R6 + schema ----
KEYS = {"file", "patient_uhid", "individual_id", "admission_ip", "admission_match_by", "status", "rung", "score", "margin", "evidence", "flags"}


@pytest.mark.parametrize("row", [idrow(), idrow(name="Nobody At All"), idrow(uhid="", name=""), {"pages": []}])
def test_schema(row):
    import json
    r = one(row)
    assert KEYS <= set(r) and r["status"] in ("linked", "unresolved")
    assert isinstance(r["evidence"], list) and isinstance(r["flags"], list) and r["rung"] in ("R1", "R2", "R3", "R4+R5", "R6")
    assert r["admission_match_by"] in ("ip_number", "date_window", "visit_date", "none")
    json.dumps(r)
    if r["status"] == "unresolved":
        assert r["patient_uhid"] is None and r["individual_id"] is None and r["admission_ip"] is None and r["rung"] == "R6" and r["reasons"]
    else:
        assert r["patient_uhid"] and r["individual_id"]


def test_scorecard_counts():
    rows = files_for("v1", [idrow(), idrow(uhid="UHID-100601", name="Ramesh Kumar", date="2026-07-12"), idrow(uhid="", name="")])
    _, card = resolve(rows)
    c = card["v1"]
    assert c["files"] == 3 and c["misread_uhids_corrected"] == 1 and c["no_readable_uhid"] == 1 and c["mixed_folders"] == 0
