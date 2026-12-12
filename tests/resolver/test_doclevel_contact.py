"""Document-level linking + DOB / mobile evidence. Synthetic fixtures only (numbers and names are invented)."""
import datetime as dt
from helpers import RC, HOSP, registry_rows, visit_rows, idrow
from classifier.resolver.registry import Registry
from classifier.resolver import ladder as L, config as C, contact as CT, documents as DOC, doclevel as DL, evidence as E
from classifier.identity import normalize as N

M1, M2, M9, MREL = "9876501234", "9123405678", "9988776655", "9000011122"


def rows():
    rs = [dict(r) for r in registry_rows()]
    by = {r["individual_id"]: r for r in rs}
    by["i1"].update(contact_dob="1980-05-17", mobiles="{+91%s}" % M1)
    by["i2"].update(contact_dob="1965-02-02", mobiles="{+91%s}" % M2, ec_mobile=MREL)
    rs.append({"individual_id": "i9", "kx_uhid": "UHID-900009", "old_kx_uhids": "", "name": "Ramesh Kumar Singh", "gender": "M", "age": "46", "hospital_uid": RC,
               "contact_dob": "1979-01-01", "mobiles": "{+91%s}" % M9})
    return rs


def reg(): return Registry(rows(), visit_rows())


def page(n, **kw):
    return {"page": n, "uhid": "", "ip_number": "", "patient_name": "", "age_sex": "", "hospital": HOSP, "document_date": "", **kw}


def row(pages, sha="s"):
    return {"sha256": sha, "pages": pages, "pages_read": len(pages)}


def resolve(items, cfg=None):
    recs, _ = L.Resolver(reg(), cfg or C.load()).resolve([{"file": f, "batch": b, "row": r} for f, b, r in items])
    return {r["file"]: r for r in recs}


def test_parse_mobile():
    assert N.parse_mobile("+91 98765-01234") == M1 and N.parse_mobile("098765 01234") == M1
    assert N.parse_mobile("12345") is None and N.parse_mobile("1111111111") is None
    assert N.parse_mobiles("{+91%s,+91%s}" % (M1, M2)) == sorted([M1, M2])


def test_dob_with_name_links_when_no_uhid():
    p = page(1, patient_name="Ramesh Kumar", age_sex="45/M", dob="1980-05-17", document_date="2026-07-11")
    r = resolve([("a", "", row([p]))])["a"]
    assert r["status"] == "linked" and r["individual_id"] == "i1" and any("contact" in e for e in r["evidence"])


def test_mobile_with_name_links_when_no_uhid():
    p = page(1, patient_name="Lakshmi Devi", age_sex="60/F", mobile="+91 " + M2)
    assert resolve([("a", "", row([p]))])["a"]["individual_id"] == "i2"


def test_no_name_token_no_link():
    p = page(1, patient_name="Zubin Mehta", age_sex="45/M", dob="1980-05-17")
    assert resolve([("a", "", row([p]))])["a"]["status"] != "linked"
    assert not CT.strong(E.build(row([p])), reg().inds["i1"])


def test_relative_mobile_is_weak_never_alone():
    p = page(1, patient_name="Lakshmi Devi", age_sex="60/F", mobile=MREL)
    ev = E.build(row([p]))
    assert CT.strong(ev, reg().inds["i2"]) == [] and CT.weak(ev, reg().inds["i2"])
    assert resolve([("a", "", row([p]))])["a"]["status"] != "linked"


def test_contact_does_not_override_age_or_sex():
    p = page(1, patient_name="Ramesh Kumar", age_sex="20/F", dob="1980-05-17", document_date="2026-07-11")
    assert resolve([("a", "", row([p]))])["a"]["status"] != "linked"


def test_other_persons_mobile_with_their_name_is_a_veto():
    # a page for "Ramesh Kumar Singh" carrying i1's UHID (wrong patient) and i9's own mobile: i9 is the person, i1 is vetoed
    p = page(1, uhid="UHID-100001", patient_name="Ramesh Kumar Singh", age_sex="45/M", mobile=M9)
    ev = E.build(row([p]))
    assert CT.veto(ev, reg().inds["i1"], reg()) == "contact_other_person_mobile"
    assert CT.veto(ev, reg().inds["i9"], reg()) is None
    assert resolve([("a", "", row([p]))])["a"].get("individual_id") != "i1"


def test_dob_of_other_registered_person_with_their_name_is_a_veto_but_a_shared_dob_alone_is_not():
    p = page(1, uhid="UHID-100001", patient_name="Ramesh Kumar Singh", age_sex="45/M", dob="1979-01-01")
    assert CT.veto(E.build(row([p])), reg().inds["i1"], reg()) == "contact_other_person_dob"
    q = page(1, uhid="UHID-100001", patient_name="Ramesh Kumar", age_sex="45/M", dob="1965-02-02")     # i2's birth date, i2's name absent
    assert CT.veto(E.build(row([q])), reg().inds["i1"], reg()) is None


def _pages_rows(sha, spec):
    return [{"id": f"{sha}_{i}", "sha256": sha, "page": i, "form_code": c, "blank": None} for i, c in enumerate(spec)]


def test_mixed_file_links_each_document_to_its_own_patient():
    sha = "f" * 8
    pgs = [page(1, uhid="UHID-100001", patient_name="Ramesh Kumar", age_sex="45/M"), page(2, patient_name="Ramesh Kumar", age_sex="45/M"),
           page(3, uhid="UHID-200002", patient_name="Lakshmi Devi", age_sex="60/F"), page(4, patient_name="Lakshmi Devi", age_sex="60/F")]
    ids = {sha: {**row(pgs, sha), "src": "x.pdf"}}
    files = [{"file": "x.pdf", "sha256": sha, "batch": "folder"}]
    pages = DOC.load_pages.__globals__["defaultdict"](list)
    pages[sha] = _pages_rows(sha, ["LAB_REPORT", "LAB_REPORT", "DISCHARGE_SUMMARY", "DISCHARGE_SUMMARY"])
    units, uids, umap, _ = DOC.split(files, ids, pages)
    assert [(umap[u["file"]]["start"], umap[u["file"]]["end"]) for u in units] == [(1, 2), (3, 4)]
    cfg, rg = C.load(), reg()
    base, _ = DL.run_paths(files, ids, rg, cfg, (None, None, None), False, False)
    assert base[0]["status"] != "linked"                                   # the whole file mixes two patients: no link
    docs, _ = DL.run_paths(units, uids, rg, cfg, (None, None, None), False, False)
    assert [d["individual_id"] for d in docs] == ["i1", "i2"]
    assert DL.audit(docs[0], uids[units[0]["sha256"]], rg, cfg) == []


def test_document_with_another_patient_is_linked_to_that_patient_not_the_files():
    sha = "e" * 8
    pgs = [page(1, uhid="UHID-100001", patient_name="Ramesh Kumar", age_sex="45/M"), page(2, uhid="UHID-100001", patient_name="Ramesh Kumar", age_sex="45/M"),
           page(3, uhid="UHID-100001", patient_name="Anil Shetty", age_sex="40/M", ip_number="IP-90")]
    ids = {sha: {**row(pgs, sha), "src": "y.pdf"}}
    files = [{"file": "y.pdf", "sha256": sha, "batch": "folder"}]
    pages = DOC.load_pages.__globals__["defaultdict"](list)
    pages[sha] = _pages_rows(sha, ["LAB_REPORT", "LAB_REPORT", "DISCHARGE_SUMMARY"])
    units, uids, umap, _ = DOC.split(files, ids, pages)
    docs, _ = DL.run_paths(units, uids, reg(), C.load(), (None, None, None), False, False)
    assert [d["individual_id"] for d in docs] == ["i1", "i7"]          # i7 = Anil Shetty (name + IP-90): never the file's patient i1


def test_sheet_page_takes_its_documents_link_and_counts_both():
    from classifier.resolver import sheet as SH
    docs = [{"file": "x", "status": "linked", "individual_id": "i1", "patient_uhid": "UHID-100001", "rung": "R1", "doc": {"start": 1, "end": 2}},
            {"file": "x", "status": "unresolved", "individual_id": None, "reasons": ["no_uhid"], "doc": {"start": 3, "end": 3}}]
    pages = [{"sha256": "s", "page": n, "form_code": "LAB_REPORT"} for n in (0, 1, 2)]      # pages.jsonl is 0-based
    rows, stat = SH.rows_for([], [{"file": "x", "sha256": "s"}], pages, {}, reg(), docs)
    assert [r[2] for r in rows] == ["linked", "linked", "unlinked"] and stat["linked"] == 2
    assert SH.doc_counts(docs) == {"files": 1, "files_linked": 0, "files_partial": 1, "documents": 2, "documents_linked": 1}


def test_folder_only_link_with_a_different_page_name_is_vetoed_but_other_rungs_stay_soft():
    rg, cfg = reg(), C.load()
    row_ = row([page(1, patient_name="Anil Shetty", age_sex="40/M")], "d" * 8)
    soft = []
    assert DL.audit({"individual_id": "i1", "rung": "FAMILY"}, row_, rg, cfg, soft_out=soft) == ["folder_only_name_disagrees"]
    soft = []
    assert DL.audit({"individual_id": "i1", "rung": "R2"}, row_, rg, cfg, soft_out=soft) == [] and "name_disagrees" in soft


def test_no_number_link_whose_name_and_age_both_disagree_is_vetoed():
    rg, cfg = reg(), C.load()
    row_ = row([page(1, patient_name="Anil Shetty", age_sex="12/M")], "c" * 8)     # i1 is Ramesh Kumar, 45
    assert DL.audit({"individual_id": "i1", "rung": "R4+R5", "flags": ["no_readable_uhid"]}, row_, rg, cfg) == ["no_uhid_name_and_age_disagree"]
    assert DL.audit({"individual_id": "i1", "rung": "R4+R5", "flags": []}, row_, rg, cfg) == []


def test_unregistered_mobile_or_dob_on_a_page_is_not_a_crash():
    p = page(1, uhid="UHID-100001", patient_name="Ramesh Kumar", mobile="9000000001", dob="1990-09-09")
    assert CT.veto(E.build(row([p])), reg().inds["i1"], reg()) is None
