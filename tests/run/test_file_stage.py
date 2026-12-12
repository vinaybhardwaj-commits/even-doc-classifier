"""Stage `file` against the Even contract: A/B/C documents, app-data layout, type map, unlinked/unmapped routing, idempotency, moves, schema, sinks.
Synthetic 3-file fixture, no GCS, no models."""
import csv, glob, hashlib, json, os
import pytest
from classifier.run import file_stage as FS, filing_even as FE, filing_types as FT
from classifier.run.config import Ctx, write_jsonl_atomic

fitz = pytest.importorskip("fitz")
H = "EHRC"
K = f"filing-staging/{H}"
PULSE = {"DISCHARGE_SUMMARY": "DISCHARGE_SUMMARY", "ABG_REPORT": "LAB_REPORTS", "PROGRESS_NOTE": "PATIENT_CHART", "BLANK_OR_STRUCK_THROUGH": "OTHER"}
IDS = {"kx_uhid": "AH0000/000123", "individual_uid": "ind-uid-1", "member_uid": "mem-uid-1", "account_uid": "acc-uid-1", "membership_id": "mship-1"}


def pdf(tag, n):
    d = fitz.open()
    for i in range(n): d.new_page().insert_text((72, 72), f"{tag}{i}")
    b = d.tobytes(); d.close(); return b


def texts(data):
    d = fitz.open(stream=data, filetype="pdf"); out = [p.get_text().strip() for p in d]; d.close(); return out


def page_rows(sha, forms):
    return [{"id": f"{sha}_{i:04d}", "sha256": sha, "page": i, "path": "p", "form_code": f, "form_name": f.title(), "family": "F", "pulse_class": PULSE[f],
             "decided_by": "title_rule", "blank": None, "vendor": "V1", "catalogue_version": "v5"} for i, f in enumerate(forms)]


def write_visits(c, rows):
    with open(c.p("resolve", "visits.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["uhid", "encounter_id", "hospital_uid", "visit_type", "visit_date", "discharge_date"]); w.writerows(rows)


def write_map(c, rows):
    with open(c.filing_uid_map, "w", newline="") as f:
        w = csv.writer(f); w.writerow(FE.UidMap.COLS); w.writerows(rows)


@pytest.fixture
def run_dir(tmp_path):
    objs = tmp_path / "objects"; objs.mkdir()
    blobs = {"A": pdf("A", 4), "B": pdf("B", 3), "C": pdf("C", 2)}
    sha = {k: hashlib.sha256(v).hexdigest() for k, v in blobs.items()}
    for k, v in blobs.items(): (objs / sha[k]).write_bytes(v)
    c = Ctx(out=str(tmp_path / "out"), hospital=H, objects_dir=str(objs), log=lambda *a: None)
    write_jsonl_atomic(c.pages_jsonl, page_rows(sha["A"], ["DISCHARGE_SUMMARY"] * 2 + ["ABG_REPORT"] * 2) + page_rows(sha["B"], ["PROGRESS_NOTE"] * 3) + page_rows(sha["C"], ["ABG_REPORT"] * 2))
    rel = {"A": "EVEN RACE COURSE ROAD/V1/case-1/a.pdf", "B": "EVEN RACE COURSE ROAD/V1/case-2/b.pdf", "C": "EVEN RACE COURSE ROAD/V2/case-3/c.pdf"}
    write_jsonl_atomic(c.files_jsonl, [{"file": rel[k], "sha256": sha[k], "batch": "", "vendor": "V1", "rel": rel[k], "paths": [rel[k]] + (["EVEN RACE COURSE ROAD/V2/dup/a.pdf"] if k == "A" else []),
                                        "batches": ["V1"], "folders": [], "duplicate_across_folders": k == "A"} for k in "ABC"])
    write_jsonl_atomic(c.ingest_manifest, [{"sha256": sha[k], "rel": rel[k], "object": f"objects/{sha[k]}", "status": "uploaded", "paths": [rel[k]], "vendor": "V1"} for k in "ABC"])
    base = {"patient_uhid": None, "individual_id": None, "admission_ip": None, "admission_match_by": "none", "score": 1, "margin": 1, "evidence": [], "flags": [], "reasons": []}
    write_jsonl_atomic(c.p("resolve", "results.jsonl"), [
        {**base, "file": rel["A"], "patient_uhid": "AH0000/000123", "individual_id": "ind-1", "admission_ip": "IP-77", "admission_match_by": "ip_number", "status": "linked", "rung": "R1", "evidence": ["uhid:exact(+10)"]},
        {**base, "file": rel["B"], "status": "unresolved", "rung": "R6", "reasons": ["R1:no_uhid"], "flags": ["no_readable_uhid"]},
        {**base, "file": rel["C"], "patient_uhid": "AH0000/000999", "individual_id": "ind-9", "status": "linked", "rung": "R3", "flags": ["mixed_pages"]}])
    write_visits(c, [["AH0000/000123", "IP-77", "u", "IP", "2026-11-28 09:00:00+05:30", "2026-12-02 11:00:00+05:30"]])
    reads = [{"kind": "read", "id": f"{sha['A']}_{i:04d}", "doc_id": f"{sha['A']}#0-1", "label": "DISCHARGE_SUMMARY", "cls": "DISCHARGE_SUMMARY", "engine": "max-lanes", "route_reason": "external:max-lanes",
              "text": f"summary page {i}", "confidence": 0.97} for i in (0, 1)]
    reads.append({"kind": "extract", "doc_id": f"{sha['A']}#0-1", "cls": "DISCHARGE_SUMMARY", "page_ids": [r["id"] for r in reads], "engine": "max-lanes", "confidence": 0.8,
                  "identity": {"patient_name": {"value": "N", "engine": "e", "confidence": 0.7}, "document_date": {"value": "2026-12-01", "engine": "e", "confidence": 0.7}},
                  "fields": {"medicines": {"value": ["m1"], "engine": "e", "confidence": 0.7}}})
    write_jsonl_atomic(c.read_out, reads)
    c.filing_dir = str(tmp_path / "stage"); c.filing_uid_map = str(tmp_path / "uidmap.csv"); write_map(c, [[IDS[k] for k in FE.UidMap.COLS]])
    return c, sha, rel, tmp_path


def tree(root):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs: out[os.path.relpath(os.path.join(d, f), root)] = open(os.path.join(d, f), "rb").read()
    return out


def jl(root, rel): return json.load(open(os.path.join(root, rel)))


def staged(root):
    """doc_id -> {'A': data, 'B': data, 'prov': dict, 'A_path'} for every filed document; and C wrappers by event id."""
    out, ev = {}, {}
    assert not [r for r in tree(root) if "/firestore/B/" in r]                                         # B is never staged for apply: Even's trigger on A writes it
    for rel, b in tree(root).items():
        if "/firestore/A/" in rel:
            a = json.loads(b)["data"]; out[a["additional_metadata"]["drive_file_id"]] = {"A": a, "prov": json.loads(a["additional_metadata"]["mrd_scan"]), "A_path": json.loads(b)["path"]}
        elif "/firestore/C/" in rel: ev[json.loads(b)["data"]["uid"]] = json.loads(b)
    for rel, b in tree(root).items():
        if "/firestore/preview_only/B/" in rel:
            d = json.loads(b)["data"]
            for v in out.values():
                if v["A"]["uid"] == d["source_uid"]: v["B"] = d
    return out, ev


def man(root): return [json.loads(l) for l in open(os.path.join(root, K, "manifest.jsonl"))]


def test_layout_split_ranges_and_three_writes(run_dir):
    c, sha, rel, tp = run_dir
    info = FS.run(c); root = c.filing_dir
    assert info["documents"] == 4 and info["files"] == 3 and info["skipped"] == {} and info["by_status"] == {"filed": 2, "unlinked": 2} and info["events"] == 1
    st, ev = staged(root)
    ds, lab = st[f"{sha['A']}:1-2"], st[f"{sha['A']}:3-4"]
    for d, pages in ((ds, ["A0", "A1"]), (lab, ["A2", "A3"])):
        obj = f"{K}/gcs/members/ind-uid-1/mrd_scans/IP77/{d['A']['uid']}.pdf"
        assert texts(open(os.path.join(root, obj), "rb").read()) == pages                            # exactly that page range, at the app-data layout
        assert d["A_path"] == f"accounts/acc-uid-1/members/mem-uid-1/miscellaneous_documents/{d['A']['uid']}"
        assert d["B"]["source_path"] == f"members/ind-uid-1/mrd_scans/IP77/{d['A']['uid']}.pdf"
    for k, n in (("B", 3), ("C", 2)):
        assert texts(open(os.path.join(root, f"{K}/_unlinked/{sha[k]}:1-{n}.pdf"), "rb").read()) == [f"{k}{i}" for i in range(n)]
    assert not [p for p in tree(root) if "ind-9" in p or (sha["B"] in p and "firestore" in p)]       # unlinked / held: no Firestore docs, no patient path
    pv = jl(root, f"{K}/firestore/preview_only/B/{ds['A']['uid']}.json")                              # the B preview: audit only, marked, never an apply file
    assert pv["preview_only"] is True and pv["write"] == "PREVIEW_ONLY_NEVER_APPLY" and pv["data"]["uid"] == "preview-only-" + ds["A"]["uid"] and pv["data"]["source_uid"] == ds["A"]["uid"]
    assert sorted(p for p in tree(os.path.join(root, K, "firestore"))) == sorted([f"A/{d['A']['uid']}.json" for d in (ds, lab)] + [f"preview_only/B/{d['A']['uid']}.json" for d in (ds, lab)] + ["C/ip-ind-uid-1-IP77.json"])
    assert len(ev) == 1 and list(tree(os.path.join(root, K, "firestore", "C"))) == ["ip-ind-uid-1-IP77.json"]
    for name in ("manifest.jsonl", "summary.json", "index.csv"): assert os.path.exists(os.path.join(root, K, name))


def test_even_documents_match_the_contract(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c); st, ev = staged(c.filing_dir)
    ds, lab = st[f"{sha['A']}:1-2"], st[f"{sha['A']}:3-4"]
    A, B = ds["A"], ds["B"]
    assert A["custodian"] == "EVEN" and A["upload_timestamp"] == A["document"]["upload_timestamp"] == A["document"]["last_status"]["timestamp"] and A["document"]["last_status"]["status"] == "ACTIVE"
    assert A["document"]["uid"] == A["uid"] and A["document"]["ip_uid"] == "IP77" == A["additional_metadata"]["ip_uid"]
    assert A["document"]["name"] == f"{H}_AH0000-000123_20261201_DISCHARGE_SUMMARY_01.pdf" and lab["A"]["document"]["name"] == f"{H}_AH0000-000123_20261128_ABG_REPORT_01.pdf"
    assert A["document"]["classification"]["types"] == [{"type": "DISCHARGE_SUMMARY"}] and lab["A"]["document"]["classification"]["types"] == [{"type": "LAB_REPORTS"}]
    assert A["document"]["upload_uri"] == f"https://storage.googleapis.com/<project>-app-data/members/ind-uid-1/mrd_scans/IP77/{A['uid']}.pdf" and len(A["document"]["md5"]) == 32      # local dry run, no bucket: marked placeholder
    am = A["additional_metadata"]
    assert am["drive_file_id"] == f"{sha['A']}:1-2" and am["group_name"] == "DISCHARGE_SUMMARY" and am["document_received_date"] == "2026-12-01" and am["modified_by"] == FE.MODIFIED_BY
    pv = json.loads(am["mrd_scan"])                                                                    # our provenance: only here, as a string
    assert pv["link"]["path"] == "A" and pv["link"]["rung"] == "R1" and pv["source"]["paths"][1] == "EVEN RACE COURSE ROAD/V2/dup/a.pdf" and pv["quality"]["reader"] == "max-lanes"
    assert pv["extracted_fields"]["fields"]["medicines"]["value"] == ["m1"] and pv["text_ref"].endswith(f"{A['uid']}.text.json") and pv["created_at"].endswith("Z")
    assert set(A) == {"uid", "upload_timestamp", "document", "custodian", "additional_metadata"} and set(B) <= {"uid", "sha", "source", "source_uid", "member_uid", "account_uid", "individual_uid", "uploaded_document", "document_types", "digital_values_extracted", "source_path"}
    pdf_bytes = open(os.path.join(c.filing_dir, K, "gcs", B["source_path"]), "rb").read()
    assert B["sha"] == hashlib.sha256(pdf_bytes).hexdigest() and A["document"]["md5"] == hashlib.md5(pdf_bytes).hexdigest()
    assert B["uid"] == "preview-only-" + A["uid"] and not hasattr(FE, "get_uid_from_string") and B["source_uid"] == A["uid"] and B["source"] == "MISCELLANEOUS_DOCUMENT" and B["digital_values_extracted"] is False
    assert (B["member_uid"], B["account_uid"], B["individual_uid"]) == ("mem-uid-1", "acc-uid-1", "ind-uid-1") and B["document_types"] == ["DISCHARGE_SUMMARY"] and B["uploaded_document"] == A["document"]
    w = ev["ip-ind-uid-1-IP77"]; C = w["data"]
    assert w["path"] == "individuals/ind-uid-1/ip_events/ip-ind-uid-1-IP77" and w["write"] == "create_if_missing_else_array_union"
    assert w["array_union"]["misc_document_uids"] == C["misc_document_uids"] == sorted([A["uid"], lab["A"]["uid"]])
    assert (C["individual_uid"], C["membership_id"], C["ip_uid"], C["uhid"]) == ("ind-uid-1", "mship-1", "IP77", "AH0000/000123")
    hd = C["ipd_details"]["hospitalization_details"]
    assert hd["admission_date"] == "2026-11-28" and hd["discharge_date"] == "2026-12-02" and hd["is_still_hospitalized"] is False and hd["discharge_summary_documents"] == [A["document"]]
    tx = jl(c.filing_dir, f"{K}/text/{A['uid']}.text.json")
    assert [p["text"] for p in tx["pages"]] == ["summary page 0", "summary page 1"] and "summary page" not in json.dumps(A)         # text is a file, never inline


def test_every_staged_document_validates_against_the_contract_schema(run_dir):
    jsonschema = pytest.importorskip("jsonschema")
    c, sha, rel, tp = run_dir
    FS.run(c); st, ev = staged(c.filing_dir)
    V = FE.validators(); assert V and len(st) == 2 and ev
    psch = json.load(open(FS.SCHEMA_PATH)); PV = jsonschema.validators.validator_for(psch)(psch)
    for d in st.values():
        assert not V["A"](d["A"]) and not V["B"](d["B"]) and not list(PV.iter_errors(d["prov"]))
    for w in ev.values(): assert not V["C"](w["data"])
    bad = json.loads(json.dumps(next(iter(st.values()))["B"])); bad["sha"] = ""
    assert V["B"](bad)                                                                                  # an empty sha would be silently dropped by Even: caught here
    bad = json.loads(json.dumps(next(iter(st.values()))["A"])); del bad["additional_metadata"]["ip_uid"]
    assert V["A"](bad)
    full = json.load(open(os.path.join(os.path.dirname(FS.SCHEMA_PATH), "even_scan_doc.schema.json")))          # and the contract schema applied whole, to a complete A+B+C triple
    d0 = next(iter(st.values())); trip = {"miscellaneous_document": d0["A"], "all_document": d0["B"], "ip_event": next(iter(ev.values()))["data"]}
    assert not list(jsonschema.Draft7Validator({**full, "$schema": "http://json-schema.org/draft-07/schema#"}).iter_errors(trip))


def test_ip_normalisation_is_the_karexpert_rule():
    assert FE.norm_ip("IP-259") == "IP259" and FE.norm_ip(" ip / 12-3 ") == "IP123" and FE.norm_ip(None) == ""


def test_type_table_covers_every_catalogue_form():
    rows = FT.rows()
    assert len([r for r in rows if r["catalogue"] == "form_catalogue.csv"]) == 154 and all(r["medical_document_type"] in FT.ENUM and r["medical_document_type"] not in FT.FORBIDDEN for r in rows)
    by = {r["form_code"]: r["medical_document_type"] for r in rows}
    assert by["DISCHARGE_SUMMARY"] == "DISCHARGE_SUMMARY" and by["NOT_A_FORM_TITLE"] == "OTHER" and by["CONSENT_HOSPITALIZATION"] == "CONSENT_FORM" and by["FACESHEET"] == "PATIENT_CHART"
    assert FT.type_of(None) == "OTHER" and FT.type_of("SOMETHING_NEW") == "OTHER"
    assert open(FT.TABLE, encoding="utf-8", newline="").read() == FT.table_text()                       # docs/filing/form_type_map.csv is the generated table


def test_unlinked_held_and_unmapped_get_no_firestore_docs(run_dir):
    c, sha, rel, tp = run_dir
    write_map(c, [])                                                                                    # no Even ids at all: the linked file is "unmapped"
    info = FS.run(c); t = tree(c.filing_dir)
    assert info["by_status"] == {"unmapped": 2, "unlinked": 2} and info["events"] == 0
    assert not [p for p in t if "/firestore/" in p or "/gcs/" in p]
    assert f"{K}/_unmapped/AH0000-000123/{sha['A']}:1-2.pdf" in t and f"{K}/_unmapped/AH0000-000123/{sha['A']}:3-4.json" in t
    side = json.loads(t[f"{K}/_unmapped/AH0000-000123/{sha['A']}:1-2.json"]); assert side["link"]["status"] == "linked" and side["staging_path"].endswith(".pdf")
    b = json.loads(t[f"{K}/_unlinked/{sha['B']}:1-3.json"]); cc = json.loads(t[f"{K}/_unlinked/{sha['C']}:1-2.json"])
    assert b["link"]["status"] == "unresolved" and "R1:no_uhid" in b["link"]["reasons"] and b["individual_id"] is None and b["canonical_name"] == f"{H}_UNLINKED_{sha['B'][:8]}_NODATE_PROGRESS_NOTE_01.pdf"
    assert cc["link"]["status"] == "held" and cc["link"]["held"] == "held:mixed_pages" and cc["kx_uhid"] is None and not [p for p in t if "ind-9" in p or "000999" in p]


def test_er_or_unknown_admission_is_filed_without_an_ip_event(run_dir):
    c, sha, rel, tp = run_dir
    write_visits(c, [["AH0000/000123", "IP-77", "u", "ER", "2026-11-28 09:00:00+05:30", "2026-11-28 11:00:00+05:30"]])        # the matched encounter is an ER visit
    info = FS.run(c); st, ev = staged(c.filing_dir)
    assert info["events"] == 0 and not ev and len(st) == 2
    for d in st.values():
        assert d["A"]["document"]["ip_uid"] == "" and d["B"]["source_path"] == f"members/ind-uid-1/mrd_scans/noip/{d['A']['uid']}.pdf"
    assert not [p for p in tree(c.filing_dir) if "/firestore/C/" in p]


def test_idempotent_rerun_is_byte_identical(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c); t1 = tree(c.filing_dir)
    info = FS.run(c); t2 = tree(c.filing_dir)
    assert info["written"] == 0 and info["unchanged"] == 4 and info["moved"] == 0 and set(t1) == set(t2)
    assert {k: v for k, v in t1.items() if not k.endswith("summary.json")} == {k: v for k, v in t2.items() if not k.endswith("summary.json")}     # PDFs, A, B, C, text, manifest, csv
    assert len(man(c.filing_dir)) == 4 and len({r["doc_id"] for r in man(c.filing_dir)}) == 4 and len([p for p in t2 if p.endswith(".pdf")]) == 4


def test_moves_leave_no_duplicates_and_events_follow(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c)
    # reads arrive for the lab pages; B gets linked to another admission
    rows = [json.loads(l) for l in open(c.read_out)]
    rows += [{"kind": "read", "id": f"{sha['A']}_{i:04d}", "doc_id": f"{sha['A']}#2-3", "label": "ABG_REPORT", "cls": "LAB_REPORT", "engine": "max-lanes", "route_reason": "external:max-lanes", "text": f"lab {i}", "confidence": 0.9} for i in (2, 3)]
    write_jsonl_atomic(c.read_out, rows)
    write_visits(c, [["AH0000/000123", "IP-77", "u", "IP", "2026-11-28 09:00:00+05:30", "2026-12-02 11:00:00+05:30"], ["AH0000/000555", "IP-5", "u", "IP", "2026-10-01 09:00:00+05:30", ""]])
    write_map(c, [[IDS[k] for k in FE.UidMap.COLS], ["AH0000/000555", "ind-uid-5", "mem-uid-5", "acc-uid-5", "mship-5"]])
    res = [json.loads(l) for l in open(c.p("resolve", "results.jsonl"))]
    for r in res:
        if r["file"] == rel["B"]: r.update(status="linked", rung="R4+R5", patient_uhid="AH0000/000555", individual_id="ind-5", admission_ip="IP-5", admission_match_by="date_window", flags=[], reasons=[])
    write_jsonl_atomic(c.p("resolve", "results.jsonl"), res)
    info = FS.run(c); st, ev = staged(c.filing_dir); t = tree(c.filing_dir)
    b = st[f"{sha['B']}:1-3"]; assert b["prov"]["link"]["path"] == "B" and b["A_path"].startswith("accounts/acc-uid-5/members/mem-uid-5/") and info["moved"] == 1
    assert b["A"]["document"]["ip_uid"] == "IP5" and set(ev) == {"ip-ind-uid-1-IP77", "ip-ind-uid-5-IP5"} and "discharge_date" not in ev["ip-ind-uid-5-IP5"]["data"]["ipd_details"]["hospitalization_details"]
    assert not [p for p in t if p.startswith(f"{K}/_unlinked/") and sha["B"] in p] and len([p for p in t if p.endswith(".pdf") and (sha["B"] in p or b["A"]["uid"] in p)]) == 1
    lab = st[f"{sha['A']}:3-4"]; assert jl(c.filing_dir, f"{K}/text/{lab['A']['uid']}.text.json")["pages"][0]["text"] == "lab 2" and lab["prov"]["quality"]["read_pending"] is False
    # withdraw A's link: its documents move to _unlinked, their Firestore docs and the now-empty event are removed
    for r in res:
        if r["file"] == rel["A"]: r.update(status="unresolved", patient_uhid=None, individual_id=None, rung="R6", admission_ip=None, admission_match_by="none")
    write_jsonl_atomic(c.p("resolve", "results.jsonl"), res)
    FS.run(c); st, ev = staged(c.filing_dir); t = tree(c.filing_dir)
    assert set(st) == {f"{sha['B']}:1-3"} and set(ev) == {"ip-ind-uid-5-IP5"} and f"{K}/_unlinked/{sha['A']}:1-2.pdf" in t
    assert not [p for p in t if "ind-uid-1" in p] and len({r["doc_id"] for r in man(c.filing_dir)}) == 4


def test_event_survives_a_partial_rerun(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c); before = tree(c.filing_dir)[f"{K}/firestore/C/ip-ind-uid-1-IP77.json"]
    c.filing_limit = 1; FS.run(c)                                                                       # only one file reprocessed: the event is rebuilt from the whole manifest
    assert tree(c.filing_dir)[f"{K}/firestore/C/ip-ind-uid-1-IP77.json"] == before and len(man(c.filing_dir)) == 4


def test_resegmented_file_leaves_no_stale_documents(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c)
    pages = [json.loads(l) for l in open(c.pages_jsonl)]
    for p in pages:
        if p["sha256"] == sha["A"]: p["form_code"], p["pulse_class"] = "DISCHARGE_SUMMARY", "DISCHARGE_SUMMARY"      # A is now one 4-page document
    write_jsonl_atomic(c.pages_jsonl, pages)
    FS.run(c); st, ev = staged(c.filing_dir); t = tree(c.filing_dir)
    assert set(st) == {f"{sha['A']}:1-4"} and len([p for p in t if "/firestore/A/" in p]) == 1 and len([p for p in t if "/firestore/preview_only/B/" in p]) == 1 and not [p for p in t if "/firestore/B/" in p]
    assert len([p for p in t if p.endswith(".pdf") and "/gcs/" in p]) == 1 and len(next(iter(ev.values()))["data"]["misc_document_uids"]) == 1


def test_summary_and_index(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c); k = os.path.join(c.filing_dir, K)
    s = json.load(open(os.path.join(k, "summary.json")))
    assert s["documents"] == 4 and s["files"] == 3 and s["pages"] == 9 and s["linked"] == 2 and s["linked_pct"] == 50.0 and s["by_status"] == {"filed": 2, "unlinked": 2}
    assert s["by_link_status"] == {"linked": 2, "unresolved": 1, "held": 1} and s["by_admission_match"] == {"ip_number": 2} and s["ip_events"] == 1 and s["with_ip_event"] == 2
    assert s["by_medical_document_type"] == {"DISCHARGE_SUMMARY": 1, "LAB_REPORTS": 1}
    assert s["by_form"] == {"ABG_REPORT": 2, "DISCHARGE_SUMMARY": 1, "PROGRESS_NOTE": 1} and s["read_coverage"]["fully_read"] == 1 and s["read_coverage"]["read_pending"] == 3
    rows = list(csv.DictReader(open(os.path.join(k, "index.csv"), newline="")))
    assert len(rows) == 4 and {r["status"] for r in rows} == {"filed", "unlinked"} and "EVEN RACE COURSE ROAD/V1/case-1/a.pdf | EVEN RACE COURSE ROAD/V2/dup/a.pdf" in [r["source_paths"] for r in rows]
    assert {r["medical_document_type"] for r in rows if r["status"] == "filed"} == {"DISCHARGE_SUMMARY", "LAB_REPORTS"}


def test_missing_object_and_bad_range_are_skipped_not_guessed(run_dir):
    c, sha, rel, tp = run_dir
    os.remove(os.path.join(c.objects_dir, sha["B"]))                                       # object absent
    pages = [json.loads(l) for l in open(c.pages_jsonl)] + page_rows(sha["C"], ["ABG_REPORT"] * 2 + ["PROGRESS_NOTE"] * 2)[2:]       # C claims 4 pages, file has 2
    write_jsonl_atomic(c.pages_jsonl, pages)
    info = FS.run(c)
    assert info["skipped"] == {"object_missing": 1, "range_beyond_file": 1} and info["documents"] == 3
    t = tree(c.filing_dir)
    assert not [p for p in t if sha["B"] in p and not p.endswith("manifest.jsonl")] and not [p for p in t if f"{sha['C']}:3-4" in p]


def test_blank_documents_are_not_filed_and_blank_pages_do_not_name_a_document(run_dir):
    c, sha, rel, tp = run_dir
    pages = [json.loads(l) for l in open(c.pages_jsonl)]
    for p in pages:
        if p["sha256"] == sha["C"]: p["form_code"], p["pulse_class"] = "BLANK_OR_STRUCK_THROUGH", "OTHER"            # standalone blank document
        if p["sha256"] == sha["A"] and p["page"] >= 2: p["form_code"], p["pulse_class"] = "BLANK_OR_STRUCK_THROUGH", "OTHER"      # struck-through pages after a discharge summary
    write_jsonl_atomic(c.pages_jsonl, pages)
    info = FS.run(c); st, ev = staged(c.filing_dir)
    assert info["skipped"] == {"blank_only": 1} and info["documents"] == 2
    d = st[f"{sha['A']}:1-4"]; assert d["prov"]["form"]["code"] == "DISCHARGE_SUMMARY" and d["A"]["document"]["classification"]["types"] == [{"type": "DISCHARGE_SUMMARY"}]
    assert not [p for p in tree(c.filing_dir) if sha["C"] in p and not p.endswith(("manifest.jsonl", "index.csv", "blank_form.jsonl"))]
    bf = [json.loads(l) for k, v in tree(c.filing_dir).items() if k.endswith("blank_form.jsonl") for l in v.decode().splitlines()]; assert [(b["sha256"], b["start"]) for b in bf] == [(sha["C"], 1)]      # the review stage turns this list into blank_form records
    for p in pages:                                                                                     # a document that was filed and later turns out blank loses its staged copy
        if p["sha256"] == sha["B"]: p["form_code"], p["pulse_class"] = "BLANK_OR_STRUCK_THROUGH", "OTHER"
    write_jsonl_atomic(c.pages_jsonl, pages); info = FS.run(c)
    assert info["removed_stale"] == 1 and not [p for p in tree(c.filing_dir) if sha["B"] in p and not p.endswith(("manifest.jsonl", "index.csv"))]


def test_limit_takes_first_files_with_local_objects(run_dir):
    c, sha, rel, tp = run_dir
    first = sorted(sha.values())[0]
    os.remove(os.path.join(c.objects_dir, first)); c.filing_limit = 1                      # the sorted-first file has no local object: skipped, next one taken
    info = FS.run(c)
    assert info["files"] == 1 and info["skipped"] == {} and not [p for p in tree(c.filing_dir) if first in p and not p.endswith(("manifest.jsonl", "index.csv"))]


def test_sinks_never_leave_filing_staging(tmp_path):
    s = FS.LocalSink(str(tmp_path / "d"))
    for bad in ("other/x.pdf", "filing-staging/../x", "/etc/passwd", "filing-stagingx/a"):
        with pytest.raises(ValueError): s.put(bad, b"x")
        with pytest.raises(ValueError): s.delete(bad)
    assert s.put("filing-staging/a/b.json", b"1") is True and s.put("filing-staging/a/b.json", b"1") is False and s.delete("filing-staging/a/b.json") is True


class FakeBlob:
    def __init__(self, store, name): self.s, self.name = store, name
    def exists(self): return self.name in self.s
    def download_as_bytes(self): return self.s[self.name]
    def upload_from_string(self, d): self.s[self.name] = d
    def delete(self): del self.s[self.name]


class FakeClient:
    def __init__(self, store): self.store = store
    def bucket(self, name): assert name == FS.BUCKET; return self
    def blob(self, name): return FakeBlob(self.store, name)


def test_gcs_sink_writes_only_under_filing_staging_and_reads_objects(run_dir):
    c, sha, rel, tp = run_dir
    c.filing_dir = None                                                                     # real (GCS) path, with a fake client
    store = {f"objects/{k}": open(os.path.join(c.objects_dir, k), "rb").read() for k in sha.values()}
    c.objects_dir = None
    seen = set(store); before = dict(store)
    kw = dict(sink=FS.GcsSink(client=FakeClient(store)), fetch=lambda s, row: FS.fetch_object(c, s, row, gcs_client=FakeClient(store)))
    with pytest.raises(SystemExit): FS.run(c, **kw)                                                    # no bucket: refused before any read or write
    assert store == before
    c.filing_app_bucket = "even-prod-app-data"
    info = FS.run(c, **kw)
    new = set(store) - seen
    assert info["documents"] == 4 and new and all(k.startswith("filing-staging/") for k in new) and all(store[k] == before[k] for k in seen) and info["sink"].startswith("gcs:")
    assert FS.run(c, **kw)["written"] == 0


def test_synthetic_uids_are_refused_for_a_gcs_run_and_work_locally(run_dir):
    c, sha, rel, tp = run_dir
    c.filing_synthetic_uids = True; c.filing_uid_map = None
    info = FS.run(c); st, _ = staged(c.filing_dir)
    assert info["synthetic_uids"] and info["by_status"]["filed"] == 2 and all(d["B"]["individual_uid"].startswith("dry-ind-") for d in st.values())
    c.filing_dir = None
    with pytest.raises(SystemExit): FS.run(c, sink=FS.GcsSink(client=FakeClient({})))


def test_dry_run_never_reads_gcs(run_dir):
    c, sha, rel, tp = run_dir
    os.remove(os.path.join(c.objects_dir, sha["B"]))
    boom = type("X", (), {"bucket": lambda *a: (_ for _ in ()).throw(AssertionError("GCS touched"))})()
    assert FS.fetch_object(c, sha["B"], None, gcs_client=boom, allow_gcs=False) is None
    assert FS.run(c)["skipped"] == {"object_missing": 1}                                    # local sink: allow_gcs False, no client built


def test_stage_registered_and_off_by_default():
    from classifier.run import cli, orchestrator
    assert "file" in cli.parse_stages("file") and "file" not in cli.parse_stages(None) and orchestrator.EXTERNAL["file"] == "file_stage"
    a = cli.build_parser().parse_args(["--source", "s", "--hospital", "EHRC", "--out", "o", "--stages", "file", "--filing-dir", "d", "--filing-limit", "5", "--filing-uid-map", "m.csv", "--filing-synthetic-uids", "--filing-app-bucket", "b"])
    ctx = cli.build_ctx(a)
    assert (ctx.filing_dir, ctx.filing_limit, ctx.filing_uid_map, ctx.filing_synthetic_uids, ctx.filing_app_bucket, ctx.stages) == ("d", 5, "m.csv", True, "b", ["file"])


def test_uid_map_multi_row_choice_ambiguity_and_keys(run_dir):
    c, sha, rel, tp = run_dir
    row = lambda kx, ind, mem, acc, ms: [kx, ind, mem, acc, ms]
    # individual with two member rows (different accounts): the larger membership_id wins and the choice is recorded; an empty row is not usable
    write_map(c, [row("AH0000/000123", "ind-uid-1", "mem-old", "acc-old", "100000000009"), row("AH0000/000123", "ind-uid-1", "mem-new", "acc-new", "100000000123"), row("AH0000/000123", "ind-uid-1", "", "", "")])
    FS.run(c); st, ev = staged(c.filing_dir); d = next(iter(st.values()))
    assert d["B"]["member_uid"] == "mem-new" and d["B"]["account_uid"] == "acc-new" and d["A_path"].startswith("accounts/acc-new/members/mem-new/")
    assert d["A"]["additional_metadata"]["uid_choice"] == "max_membership_id;candidates=2;accounts=2;ipd_owner_determinable=false"
    assert d["prov"]["even_ids"] == {"source": "mrd_uid_map", "candidates": 2, "accounts": 2, "chosen_by": "max_membership_id", "ipd_owner_determinable": False}
    assert next(iter(ev.values()))["data"]["membership_id"] == "100000000123"
    # one UHID that maps to two individuals is never guessed: the document is unmapped
    write_map(c, [row("AH0000/000123", "ind-uid-1", "m1", "a1", "1"), row("AH0000/000123", "ind-uid-2", "m2", "a2", "2")])
    info = FS.run(c); t = tree(c.filing_dir)
    assert info["by_status"] == {"unmapped": 2, "unlinked": 2} and info["unmapped_ambiguous_uhid"] == 2 and not [p for p in t if "/firestore/A/" in p]
    # the resolver's individual_id is used when it is an individuals._id present in the map (UHID alone would be ambiguous here)
    res = [json.loads(l) for l in open(c.p("resolve", "results.jsonl"))]
    for r in res:
        if r["file"] == rel["A"]: r["individual_id"] = "ind-uid-2"
    write_jsonl_atomic(c.p("resolve", "results.jsonl"), res)
    FS.run(c); st, _ = staged(c.filing_dir)
    assert all(d["B"]["individual_uid"] == "ind-uid-2" and d["prov"]["even_ids"]["chosen_by"] == "single_row" for d in st.values()) and len(st) == 2
    # ... but only if the map agrees on the UHID
    write_map(c, [row("AH0000/000777", "ind-uid-2", "m2", "a2", "2")])
    assert FS.run(c)["unmapped_uhid_mismatch"] == 2


def test_gcs_run_is_refused_without_an_app_bucket_and_url_is_the_real_bucket(run_dir):
    c, sha, rel, tp = run_dir
    for bad in (None, "", "<project>-app-data", "has space"):
        c.filing_dir = None; c.filing_app_bucket = bad; c.filing_target = None
        store = {}
        with pytest.raises(SystemExit): FS.run(c, sink=FS.GcsSink(client=FakeClient(store)), fetch=lambda s, r: None)
        assert store == {}
    assert FE.resolve_bucket(None, "even-prod", None) == ("even-prod-app-data", False) and FE.resolve_bucket("b", "even-prod", None) == ("b", False)
    assert FE.resolve_bucket(None, None, "/tmp/x") == ("<project>-app-data", True)                      # stage (local) mode: the marked placeholder
    c.filing_dir = c.filing_dir or str(tp / "stage"); c.filing_app_bucket = None; c.filing_target = "even-prod"
    info = FS.run(c); st, _ = staged(c.filing_dir)
    assert info["app_bucket"] == "even-prod-app-data" and info["upload_uri_placeholder"] is False
    for d in st.values():
        assert d["A"]["document"]["upload_uri"] == f"https://storage.googleapis.com/even-prod-app-data/{d['B']['source_path']}" and "<" not in d["A"]["document"]["upload_uri"]


def test_missing_jsonschema_fails_loudly(run_dir, monkeypatch):
    import sys
    c, sha, rel, tp = run_dir
    monkeypatch.setitem(sys.modules, "jsonschema", None)
    with pytest.raises(RuntimeError, match="jsonschema"): FS.run(c)
    with pytest.raises(RuntimeError, match="jsonschema"): FE.validators()
    assert not os.path.exists(c.filing_dir)                                                              # nothing was staged unvalidated


def _rows(root):
    return [json.loads(l) for l in open(os.path.join(root, "filing-staging", H, "manifest.jsonl"))]


def test_shards_merge_equals_unsharded_and_skip_staged_does_not_fetch(run_dir):
    import copy, shutil
    c, sha, rel, tp = run_dir
    FS.run(c); base = _rows(c.filing_dir)
    keyed = lambda rows: {r["doc_id"]: {k: v for k, v in r.items() if k != "created_at"} for r in rows}
    shutil.rmtree(c.filing_dir)
    # every file belongs to exactly one shard, deterministically
    assert [sum(FS.in_shard(s, (i, 2)) for i in range(2)) for s in sha.values()] == [1, 1, 1] and FS.parse_shard("1/3") == (1, 3) and FS.parse_shard("merge") == "merge"
    for bad in ("2/2", "x", "-1/2", "1/0"):
        with pytest.raises(SystemExit): FS.parse_shard(bad)
    for i in range(2):
        c.filing_shard = f"{i}/2"; out = FS.run(c); assert out["shard"] == f"{i}of2"
        assert not os.path.exists(os.path.join(c.filing_dir, "filing-staging", H, "manifest.jsonl"))          # a shard never writes the shared manifest / events
    assert not glob.glob(os.path.join(c.filing_dir, "filing-staging", H, "firestore", "C", "*"))
    c.filing_shard = "merge"; m = FS.run(c); assert m["merged_shards"] == 2 and m["documents"] == len(base); first = _rows(c.filing_dir)
    assert keyed(_rows(c.filing_dir)).keys() == keyed(base).keys() and {r["doc_id"]: (r["status"], r["canonical_name"], r["uid"], r["files"], r["event"]) for r in _rows(c.filing_dir)} == {r["doc_id"]: (r["status"], r["canonical_name"], r["uid"], r["files"], r["event"]) for r in base}
    assert len(glob.glob(os.path.join(c.filing_dir, "filing-staging", H, "firestore", "C", "*"))) == 1       # the ip_event exists after merge
    # resume: everything staged -> no object is fetched, nothing is rewritten, the manifest rows are complete (same created_at as staged)
    before = {p: os.path.getmtime(p) for p in glob.glob(os.path.join(c.filing_dir, "**", "*.*"), recursive=True) if any(x in p for x in ("/gcs/", "/firestore/", "/_unlinked/", "/_unmapped/"))}
    assert before
    calls = []
    for i in range(2):
        c.filing_shard = f"{i}/2"; c.filing_skip_staged = True
        out = FS.run(c, fetch=lambda s, r: calls.append(s)); assert out["written"] == 0 and out.get("skipped_staged", 0) >= 0
    assert calls == []
    c.filing_shard = "merge"; FS.run(c)
    assert _rows(c.filing_dir) == first                                              # byte-identical manifest rows, created_at read back from the staged json
    assert all(os.path.getmtime(p) == t for p, t in before.items() if os.path.exists(p))
    # a half-staged file is processed normally
    victim = next(p for p in glob.glob(os.path.join(c.filing_dir, "filing-staging", H, "gcs", "**", "*.pdf"), recursive=True)); os.remove(victim)
    n = 0
    for i in range(2):
        c.filing_shard = f"{i}/2"; calls.clear(); FS.run(c, fetch=lambda s, r, calls=calls: calls.append(s) or None); n += len(calls)
    assert n == 1                                                                       # only the file with the missing PDF is fetched again


def test_restage_meta_keeps_pdfs_and_rebuilds_metadata_from_new_reads(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c); root = os.path.join(c.filing_dir, "filing-staging", H)
    prov_of = lambda a: json.loads(a["data"]["additional_metadata"]["mrd_scan"])
    a_path = next(p for p in sorted(glob.glob(os.path.join(root, "firestore", "A", "*.json"))) if prov_of(json.load(open(p)))["quality"]["read_pending"] is False)       # the read document
    a0 = json.load(open(a_path)); b_path = a_path.replace("/A/", "/preview_only/B/")
    pdf0 = {p: os.path.getmtime(p) for p in glob.glob(os.path.join(root, "gcs", "**", "*.pdf"), recursive=True)}
    assert json.loads(a0["data"]["additional_metadata"]["mrd_scan"])["quality"]["read_pending"] is False
    os.remove(c.read_out)                                          # the reads vanish: every page is read_pending again
    calls = []; c.filing_restage_meta = True
    out = FS.run(c, fetch=lambda s, r: calls.append(s))
    assert calls == [] and out["skipped"] == {}                    # no object fetched, no schema errors
    a1 = json.load(open(a_path)); prov = json.loads(a1["data"]["additional_metadata"]["mrd_scan"])
    assert prov["quality"]["read_pending"] is True and prov["created_at"] == json.loads(a0["data"]["additional_metadata"]["mrd_scan"])["created_at"]
    assert a1["data"]["document"]["md5"] == a0["data"]["document"]["md5"] and json.load(open(b_path))["data"]["sha"]               # digests read back from the staged A / B, not recomputed from nothing
    assert all(os.path.getmtime(p) == t for p, t in pdf0.items())


def _make_c_linked(c, rel):
    rp = c.p("resolve", "results.jsonl")
    rows = [json.loads(l) for l in open(rp)]
    for r in rows:
        if r["file"] == rel["C"]: r["flags"] = []
    write_jsonl_atomic(rp, rows)


def test_no_membership_and_no_even_record_are_staged_apart(run_dir):
    import shutil
    c, sha, rel, tp = run_dir; _make_c_linked(c, rel)
    root = os.path.join(c.filing_dir, "filing-staging", H)
    FS.run(c); assert {r["status"] for r in _rows(c.filing_dir)} == {"filed", "unlinked", "unmapped"}
    # an Even individual without account / member
    nm = tp / "nomember.csv"; nm.write_text("kx_uhid,individual_uid\nAH0000/000999,ind-nm\n"); c.filing_nomember_map = str(nm)
    FS.run(c); rows = {r["status"]: r for r in _rows(c.filing_dir) if r["status"] in ("no_membership", "unmapped")}
    assert "unmapped" not in rows and rows["no_membership"]["individual_uid"] == "ind-nm"
    pdfs = glob.glob(os.path.join(root, "gcs", "members", "ind-nm", "mrd_scans", "*", "*.pdf")); assert len(pdfs) == 1                   # PDF under members/<individualUid>/mrd_scans/
    uid = os.path.basename(pdfs[0])[:-4]
    assert not glob.glob(os.path.join(root, "firestore", "A", f"{uid}.json")) and not glob.glob(os.path.join(root, "firestore", "preview_only", "B", f"{uid}.json"))      # no A / B for a non-member
    side = json.load(open(os.path.join(root, "firestore", "no_membership", "prov", f"{uid}.json"))); assert side["filing_flag"] == "no_membership"
    assert not [f for f in glob.glob(os.path.join(root, "_unmapped", "**", "*"), recursive=True) if os.path.isfile(f)]             # moved out of _unmapped
    # no Even individual at all
    del c.filing_nomember_map; nr = tp / "norec.txt"; nr.write_text("AH0000/000999\n"); c.filing_no_even_record = str(nr)
    FS.run(c); r = [x for x in _rows(c.filing_dir) if x["status"] == "no_even_record"]; assert len(r) == 1
    assert glob.glob(os.path.join(root, "_no_even_record", "*", "*.pdf")) and not [f for f in glob.glob(os.path.join(root, "gcs", "members", "ind-nm", "**", "*"), recursive=True) if os.path.isfile(f)]        # out of the even-prod package; the no_membership copy is gone
    assert open(os.path.join(root, "no_even_record.csv")).read().splitlines() == ["kx_uhid,documents", "AH0000/000999,1"]
