"""Stage `file`: split ranges, canonical naming, unlinked routing, idempotency, moves, schema, sinks. Synthetic 3-file fixture, no GCS, no models."""
import csv, hashlib, json, os
import pytest
from classifier.run import file_stage as FS
from classifier.run.config import Ctx, write_jsonl_atomic

fitz = pytest.importorskip("fitz")
H = "EHRC"


def pdf(tag, n):
    d = fitz.open()
    for i in range(n):
        d.new_page().insert_text((72, 72), f"{tag}{i}")
    b = d.tobytes(); d.close(); return b


def texts(data):
    d = fitz.open(stream=data, filetype="pdf"); out = [p.get_text().strip() for p in d]; d.close(); return out


def page_rows(sha, forms, blanks=()):
    return [{"id": f"{sha}_{i:04d}", "sha256": sha, "page": i, "path": "p", "form_code": f, "form_name": f.title(), "family": "F", "pulse_class": "PATIENT_CHART",
             "decided_by": "title_rule", "blank": i in blanks or None, "vendor": "V1", "catalogue_version": "v5"} for i, f in enumerate(forms)]


@pytest.fixture
def run_dir(tmp_path):
    objs = tmp_path / "objects"; objs.mkdir()
    blobs = {"A": pdf("A", 4), "B": pdf("B", 3), "C": pdf("C", 2)}
    sha = {k: hashlib.sha256(v).hexdigest() for k, v in blobs.items()}
    for k, v in blobs.items(): (objs / sha[k]).write_bytes(v)
    out = tmp_path / "out"
    c = Ctx(out=str(out), hospital=H, objects_dir=str(objs), log=lambda *a: None)
    pages = (page_rows(sha["A"], ["DISCHARGE_SUMMARY"] * 2 + ["ABG_REPORT"] * 2) + page_rows(sha["B"], ["PROGRESS_NOTE"] * 3) + page_rows(sha["C"], ["ABG_REPORT"] * 2))
    write_jsonl_atomic(c.pages_jsonl, pages)
    rel = {"A": "EVEN RACE COURSE ROAD/V1/case-1/a.pdf", "B": "EVEN RACE COURSE ROAD/V1/case-2/b.pdf", "C": "EVEN RACE COURSE ROAD/V2/case-3/c.pdf"}
    write_jsonl_atomic(c.files_jsonl, [{"file": rel[k], "sha256": sha[k], "batch": "", "vendor": "V1", "rel": rel[k], "paths": [rel[k]] + (["EVEN RACE COURSE ROAD/V2/dup/a.pdf"] if k == "A" else []),
                                        "batches": ["V1"], "folders": [], "duplicate_across_folders": k == "A"} for k in "ABC"])
    write_jsonl_atomic(c.ingest_manifest, [{"sha256": sha[k], "rel": rel[k], "object": f"objects/{sha[k]}", "status": "uploaded", "paths": [rel[k]], "vendor": "V1"} for k in "ABC"])
    base = {"patient_uhid": None, "individual_id": None, "admission_ip": None, "admission_match_by": "none", "score": 1, "margin": 1, "evidence": [], "flags": [], "reasons": []}
    res = [{**base, "file": rel["A"], "patient_uhid": "AH0000/000123", "individual_id": "ind-1", "admission_ip": "IP-77", "admission_match_by": "ip_number", "status": "linked", "rung": "R1", "evidence": ["uhid:exact(+10)"]},
           {**base, "file": rel["B"], "status": "unresolved", "rung": "R6", "reasons": ["R1:no_uhid"], "flags": ["no_readable_uhid"]},
           {**base, "file": rel["C"], "patient_uhid": "AH0000/000999", "individual_id": "ind-9", "status": "linked", "rung": "R3", "flags": ["mixed_pages"]}]
    write_jsonl_atomic(c.p("resolve", "results.jsonl"), res)
    os.makedirs(c.p("resolve"), exist_ok=True)
    with open(c.p("resolve", "visits.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["uhid", "encounter_id", "hospital_uid", "visit_type", "visit_date", "discharge_date"])
        w.writerow(["AH0000/000123", "IP-77", "u", "IP", "2026-11-28 09:00:00+05:30", "2026-12-02 11:00:00+05:30"])
    # reads: only the discharge summary pages of A are read; everything else is pending
    reads = [{"kind": "read", "id": f"{sha['A']}_{i:04d}", "doc_id": f"{sha['A']}#0-1", "label": "DISCHARGE_SUMMARY", "cls": "DISCHARGE_SUMMARY", "engine": "max-lanes", "route_reason": "external:max-lanes",
              "text": f"summary page {i}", "confidence": 0.97} for i in (0, 1)]
    reads.append({"kind": "extract", "doc_id": f"{sha['A']}#0-1", "cls": "DISCHARGE_SUMMARY", "page_ids": [r["id"] for r in reads], "engine": "max-lanes", "confidence": 0.8,
                  "identity": {"patient_name": {"value": "N", "engine": "e", "confidence": 0.7}, "document_date": {"value": "2026-12-01", "engine": "e", "confidence": 0.7}},
                  "fields": {"medicines": {"value": ["m1"], "engine": "e", "confidence": 0.7}}})
    write_jsonl_atomic(c.read_out, reads)
    c.filing_dir = str(tmp_path / "stage")
    return c, sha, rel, tmp_path


def tree(root):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs: out[os.path.relpath(os.path.join(d, f), root)] = open(os.path.join(d, f), "rb").read()
    return out


def metas(root):
    return {m["doc_id"]: m for m in (json.load(open(os.path.join(d, f))) for d, _, fs in os.walk(root) for f in fs if f.endswith(".json") and not f.endswith((".text.json", "summary.json")))}


def test_split_ranges_and_paths(run_dir):
    c, sha, rel, tp = run_dir
    info = FS.run(c)
    root = c.filing_dir
    assert info["documents"] == 4 and info["files"] == 3 and info["skipped"] == {}
    k = f"{root}/filing-staging/{H}"
    ds, lab = f"{sha['A']}:1-2", f"{sha['A']}:3-4"
    assert texts(open(f"{k}/ind-1/IP-77/{ds}.pdf", "rb").read()) == ["A0", "A1"]          # exactly pages 1-2 of the source
    assert texts(open(f"{k}/ind-1/IP-77/{lab}.pdf", "rb").read()) == ["A2", "A3"]
    assert texts(open(f"{k}/_unlinked/_no_admission/{sha['B']}:1-3.pdf", "rb").read()) == ["B0", "B1", "B2"]
    assert texts(open(f"{k}/_unlinked/_no_admission/{sha['C']}:1-2.pdf", "rb").read()) == ["C0", "C1"]
    for name in ("manifest.jsonl", "summary.json", "index.csv"): assert os.path.exists(f"{k}/{name}")


def test_naming_and_metadata(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c); m = metas(c.filing_dir)
    ds, lab, b, cc = m[f"{sha['A']}:1-2"], m[f"{sha['A']}:3-4"], m[f"{sha['B']}:1-3"], m[f"{sha['C']}:1-2"]
    assert ds["canonical_name"] == f"{H}_AH0000-000123_20261201_DISCHARGE_SUMMARY_01.pdf"       # '/' in the UHID -> '-', date read from the page
    assert lab["canonical_name"] == f"{H}_AH0000-000123_20261128_ABG_REPORT_01.pdf"           # no read date -> admission date
    assert b["canonical_name"] == f"{H}_UNLINKED_{sha['B'][:8]}_NODATE_PROGRESS_NOTE_01.pdf"
    assert cc["canonical_name"].startswith(f"{H}_UNLINKED_{sha['C'][:8]}_")
    assert ds["individual_id"] == "ind-1" and ds["kx_uhid"] == "AH0000/000123"
    assert ds["link"]["status"] == "linked" and ds["link"]["path"] == "A" and ds["link"]["rung"] == "R1"
    assert ds["admission"] == {"encounter_id": "IP-77", "admission_date": "2026-11-28", "discharge_date": "2026-12-02", "match_by": "ip_number"}
    assert ds["source"]["paths"] == [rel["A"], "EVEN RACE COURSE ROAD/V2/dup/a.pdf"] and ds["duplicates"] == [{"sha256": sha["A"], "path": "EVEN RACE COURSE ROAD/V2/dup/a.pdf"}]
    assert ds["form"]["code"] == "DISCHARGE_SUMMARY" and ds["form"]["catalogue_version"] == "v5" and ds["pipeline"]["catalogue_version"] == "v5"
    assert [p["n"] for p in lab["pages"]] == [3, 4] and lab["source"]["first_page"] == 3 and lab["source"]["last_page"] == 4
    assert ds["extracted_fields"]["fields"]["medicines"]["value"] == ["m1"]
    assert ds["quality"]["read_pending"] is False and ds["quality"]["reader"] == "max-lanes" and ds["quality"]["cer_tier"] == "high" and ds["text_ref"].endswith(".text.json")
    tx = json.load(open(os.path.join(c.filing_dir, ds["text_ref"])))
    assert [p["text"] for p in tx["pages"]] == ["summary page 0", "summary page 1"] and "text" not in ds                # text lives in the sidecar, not inline
    assert lab["quality"]["read_pending"] is True and lab["text_ref"] is None and lab["extracted_fields"] is None      # unread pages: pending, rerun fills them


def test_unlinked_routing_and_hold(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c); m = metas(c.filing_dir)
    b, cc = m[f"{sha['B']}:1-3"], m[f"{sha['C']}:1-2"]
    for x in (b, cc):
        assert x["individual_id"] is None and x["kx_uhid"] is None and x["staging_path"].startswith(f"filing-staging/{H}/_unlinked/_no_admission/")
        assert x["admission"]["encounter_id"] is None and x["admission"]["match_by"] == "none"
    assert b["link"]["status"] == "unresolved" and "R1:no_uhid" in b["link"]["reasons"] and b["link"]["path"] is None
    assert cc["link"]["status"] == "held" and cc["link"]["held"] == "held:mixed_pages" and "held:mixed_pages" in cc["link"]["reasons"]   # linked by the resolver, never filed under a patient
    assert not [p for p in tree(c.filing_dir) if "ind-9" in p]


def test_idempotent_rerun(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c); t1 = tree(c.filing_dir)
    info = FS.run(c); t2 = tree(c.filing_dir)
    assert set(t1) == set(t2) and info["written"] == 0 and info["unchanged"] == 4 and info["moved"] == 0
    assert {k: v for k, v in t1.items() if not k.endswith("summary.json")} == {k: v for k, v in t2.items() if not k.endswith("summary.json")}     # incl. created_at, PDFs byte-identical
    assert len([p for p in t2 if p.endswith(".pdf")]) == 4 and len(open(os.path.join(c.filing_dir, "filing-staging", H, "manifest.jsonl")).read().splitlines()) == 4


def test_rerun_fills_reads_and_moves_unlinked_to_linked(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c)
    lab_id = f"{sha['A']}:3-4"
    assert metas(c.filing_dir)[lab_id]["quality"]["read_pending"] is True
    rows = [json.loads(l) for l in open(c.read_out)]
    rows += [{"kind": "read", "id": f"{sha['A']}_{i:04d}", "doc_id": f"{sha['A']}#2-3", "label": "ABG_REPORT", "cls": "LAB_REPORT", "engine": "max-lanes", "route_reason": "external:max-lanes", "text": f"lab {i}", "confidence": 0.9} for i in (2, 3)]
    write_jsonl_atomic(c.read_out, rows)
    # B is now linked (resolver rerun): its document must move, not be duplicated
    res = [json.loads(l) for l in open(c.p("resolve", "results.jsonl"))]
    for r in res:
        if r["file"] == rel["B"]: r.update(status="linked", rung="R4+R5", patient_uhid="AH0000/000555", individual_id="ind-5", admission_ip="IP-5", admission_match_by="date_window", flags=[], reasons=[])
    write_jsonl_atomic(c.p("resolve", "results.jsonl"), res)
    info = FS.run(c); m = metas(c.filing_dir)
    assert m[lab_id]["quality"]["read_pending"] is False and m[lab_id]["text_ref"] and m[lab_id]["quality"]["cer_tier"] == "medium"
    b = m[f"{sha['B']}:1-3"]
    assert b["individual_id"] == "ind-5" and b["link"]["path"] == "B" and b["staging_path"] == f"filing-staging/{H}/ind-5/IP-5/{sha['B']}:1-3.pdf" and info["moved"] == 1
    t = tree(c.filing_dir)
    assert not [p for p in t if p.startswith(f"filing-staging/{H}/_unlinked/") and sha["B"] in p]          # old copy gone
    assert len([p for p in t if p.endswith(".pdf") and sha["B"] in p]) == 1
    man = [json.loads(l) for l in open(os.path.join(c.filing_dir, "filing-staging", H, "manifest.jsonl"))]
    assert len({r["doc_id"] for r in man}) == len(man) == 4


def test_resegmented_file_leaves_no_stale_documents(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c)
    pages = [json.loads(l) for l in open(c.pages_jsonl)]
    for p in pages:
        if p["sha256"] == sha["A"]: p["form_code"] = "DISCHARGE_SUMMARY"             # A is now one 4-page document
    write_jsonl_atomic(c.pages_jsonl, pages)
    FS.run(c); t = tree(c.filing_dir)
    assert sorted(p.split("/")[-1] for p in t if p.endswith(".pdf") and sha["A"] in p) == [f"{sha['A']}:1-4.pdf"]


def test_schema_valid_for_every_document(run_dir):
    jsonschema = pytest.importorskip("jsonschema")
    c, sha, rel, tp = run_dir
    FS.run(c)
    sch = json.load(open(FS.SCHEMA_PATH)); V = jsonschema.validators.validator_for(sch); V.check_schema(sch)
    ms = metas(c.filing_dir); assert len(ms) == 4
    for m in ms.values(): assert not list(V(sch).iter_errors(m)), m["doc_id"]
    bad = json.loads(json.dumps(next(iter(ms.values())))); bad["kx_uhid"] = None if bad["link"]["status"] == "linked" else "X1"       # linked <-> identifiers must agree
    assert list(V(sch).iter_errors(bad))
    bad2 = json.loads(json.dumps(next(iter(ms.values())))); bad2["surprise"] = 1
    assert list(V(sch).iter_errors(bad2))


def test_summary_and_index(run_dir):
    c, sha, rel, tp = run_dir
    FS.run(c); k = os.path.join(c.filing_dir, "filing-staging", H)
    s = json.load(open(os.path.join(k, "summary.json")))
    assert s["documents"] == 4 and s["files"] == 3 and s["pages"] == 9 and s["linked"] == 2 and s["linked_pct"] == 50.0
    assert s["by_link_status"] == {"linked": 2, "unresolved": 1, "held": 1} and s["by_admission_match"] == {"ip_number": 2}
    assert s["by_form"] == {"ABG_REPORT": 2, "DISCHARGE_SUMMARY": 1, "PROGRESS_NOTE": 1}
    assert s["read_coverage"]["fully_read"] == 1 and s["read_coverage"]["read_pending"] == 3 and s["read_coverage"]["pages_read"] == 2
    rows = list(csv.DictReader(open(os.path.join(k, "index.csv"), newline="")))
    assert len(rows) == 4 and rows[0]["canonical_name"].startswith(f"{H}_AH0000-000123_") and {r["link_status"] for r in rows} == {"linked", "unresolved", "held"}
    assert "EVEN RACE COURSE ROAD/V1/case-1/a.pdf | EVEN RACE COURSE ROAD/V2/dup/a.pdf" in [r["source_paths"] for r in rows]


def test_missing_object_and_bad_range_are_skipped_not_guessed(run_dir):
    c, sha, rel, tp = run_dir
    os.remove(os.path.join(c.objects_dir, sha["B"]))                                       # object absent
    pages = [json.loads(l) for l in open(c.pages_jsonl)] + page_rows(sha["C"], ["ABG_REPORT"] * 2 + ["PROGRESS_NOTE"] * 2)[2:]       # C claims 4 pages, file has 2
    write_jsonl_atomic(c.pages_jsonl, pages)
    info = FS.run(c)
    assert info["skipped"] == {"object_missing": 1, "range_beyond_file": 1} and info["documents"] == 3
    t = tree(c.filing_dir)
    assert not [p for p in t if sha["B"] in p and not p.endswith("manifest.jsonl")] and not [p for p in t if f"{sha['C']}:3-4" in p]


def test_blank_only_file_is_not_filed(run_dir):
    c, sha, rel, tp = run_dir
    pages = [json.loads(l) for l in open(c.pages_jsonl)]
    for p in pages:
        if p["sha256"] == sha["C"]: p["blank"] = True
    write_jsonl_atomic(c.pages_jsonl, pages)
    info = FS.run(c)
    assert info["skipped"] == {"blank_only": 1} and info["documents"] == 3
    FS.run(c)
    # a document that was filed and later turns out blank loses its staged copy
    pages = [json.loads(l) for l in open(c.pages_jsonl)]
    for p in pages:
        if p["sha256"] == sha["B"]: p["blank"] = True
    write_jsonl_atomic(c.pages_jsonl, pages)
    info = FS.run(c)
    assert info["removed_stale"] == 1 and info["documents"] == 2 and not [p for p in tree(c.filing_dir) if sha["B"] in p and not p.endswith("manifest.jsonl")]
    assert sum(1 for _ in open(os.path.join(c.filing_dir, "filing-staging", H, "manifest.jsonl"))) == 2 and not [r for r in open(os.path.join(c.filing_dir, "filing-staging", H, "index.csv")) if sha["B"][:8] in r]


def test_blank_pages_inside_a_document_do_not_name_it(run_dir):
    c, sha, rel, tp = run_dir
    pages = [json.loads(l) for l in open(c.pages_jsonl)]
    for p in pages:
        if p["sha256"] == sha["A"] and p["page"] >= 2: p["form_code"] = "BLANK_OR_STRUCK_THROUGH"      # 2 struck-through pages after a 2-page discharge summary: still ONE document, named by its real form
    write_jsonl_atomic(c.pages_jsonl, pages)
    FS.run(c); m = metas(c.filing_dir)[f"{sha['A']}:1-4"]
    assert m["form"]["code"] == "DISCHARGE_SUMMARY" and m["canonical_name"].endswith("_DISCHARGE_SUMMARY_01.pdf") and [p["form"] for p in m["pages"]][2:] == ["BLANK_OR_STRUCK_THROUGH"] * 2


def test_blank_class_document_is_not_filed(run_dir):
    c, sha, rel, tp = run_dir
    pages = [json.loads(l) for l in open(c.pages_jsonl)]
    for p in pages:
        if p["sha256"] == sha["C"]: p["form_code"] = "BLANK_OR_STRUCK_THROUGH"
    write_jsonl_atomic(c.pages_jsonl, pages)
    info = FS.run(c)
    assert info["skipped"] == {"blank_only": 1} and info["documents"] == 3


def test_limit_takes_first_files_with_local_objects(run_dir):
    c, sha, rel, tp = run_dir
    first = sorted(sha.values())[0]
    os.remove(os.path.join(c.objects_dir, first)); c.filing_limit = 1                      # the sorted-first file has no local object: skipped, next one taken
    info = FS.run(c)
    assert info["files"] == 1 and info["skipped"] == {} and not [p for p in tree(c.filing_dir) if first in p]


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
    info = FS.run(c, sink=FS.GcsSink(client=FakeClient(store)), fetch=lambda s, row: FS.fetch_object(c, s, row, gcs_client=FakeClient(store)))
    new = set(store) - seen
    assert info["documents"] == 4 and new and all(k.startswith("filing-staging/") for k in new) and seen <= set(store)
    assert all(store[k] == before[k] for k in seen) and info["sink"].startswith("gcs:")
    assert FS.run(c, sink=FS.GcsSink(client=FakeClient(store)), fetch=lambda s, row: FS.fetch_object(c, s, row, gcs_client=FakeClient(store)))["written"] == 0


def test_dry_run_never_reads_gcs(run_dir):
    c, sha, rel, tp = run_dir
    os.remove(os.path.join(c.objects_dir, sha["B"]))
    boom = type("X", (), {"bucket": lambda *a: (_ for _ in ()).throw(AssertionError("GCS touched"))})()
    assert FS.fetch_object(c, sha["B"], None, gcs_client=boom, allow_gcs=False) is None
    assert FS.run(c)["skipped"] == {"object_missing": 1}                                    # local sink: allow_gcs False, no client built


def test_stage_registered_and_off_by_default():
    from classifier.run import cli, orchestrator
    assert "file" in cli.parse_stages("file") and "file" not in cli.parse_stages(None) and orchestrator.EXTERNAL["file"] == "file_stage"
    a = cli.build_parser().parse_args(["--source", "s", "--hospital", "EHRC", "--out", "o", "--stages", "file", "--filing-dir", "d", "--filing-limit", "5"])
    ctx = cli.build_ctx(a); assert ctx.filing_dir == "d" and ctx.filing_limit == 5 and ctx.stages == ["file"]
