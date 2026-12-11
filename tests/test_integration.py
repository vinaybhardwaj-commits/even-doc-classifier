import json
from intake.pipeline import run_batch
from intake.vendor import classifier_v3 as V3
from tests.conftest import hdr, make_pdf, StubReader, H

SC, RV, OT = "scan@example.test", "rev@example.test", "other@example.test"


def upload(client, store, bid, who, data, name="scan.pdf", ct="application/pdf"):
    sha = H(data)
    r = client.post(f"/api/batches/{bid}/files", json={"sha256": sha, "name": name, "bytes": len(data), "content_type": ct}, headers=hdr(who))
    assert r.status_code == 200, r.text
    j = r.json()
    if not j["duplicate"]:
        store.fake_put(j["session_uri"], data)          # the browser PUT
        assert client.post(f"/api/batches/{bid}/files/{sha}/done", headers=hdr(who)).json()["status"] == "received"
    return sha, j


def test_three_file_batch_with_duplicate_end_to_end(client, store, triggered):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers=hdr("nobody@example.test")).status_code == 401
    assert client.get("/api/me", headers=hdr(SC)).json()["role"] == "scanner"
    bid = client.post("/api/batches", json={"note": "t"}, headers=hdr(SC)).json()["batch_id"]
    a, b = make_pdf(3, "a"), make_pdf(2, "b")
    sha_a, ja = upload(client, store, bid, SC, a)
    sha_b, jb = upload(client, store, bid, SC, b)
    _, jdup = upload(client, store, bid, SC, a, name="again.pdf")          # duplicate of the first file
    assert not ja["duplicate"] and not jb["duplicate"] and jdup["duplicate"]
    assert client.post(f"/api/batches/{bid}/files", json={"sha256": "9" * 64, "name": "x.exe", "bytes": 5, "content_type": "application/x-msdownload"}, headers=hdr(SC)).status_code == 400
    # other operators cannot see or touch it; reviewers can see it
    assert client.post(f"/api/batches/{bid}/close", headers=hdr(OT)).status_code == 403
    assert client.get(f"/api/batches/{bid}", headers=hdr(RV)).status_code == 200
    r = client.post(f"/api/batches/{bid}/close", headers=hdr(SC)).json()
    assert triggered == [bid] and r["job_started"] and r["received"] == 2 and r["duplicate"] == 0   # same-file-in-batch adds no second entry

    # the same file in a later batch is a recorded duplicate
    bid2 = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    assert upload(client, store, bid2, SC, b)[1]["duplicate"]
    assert client.get(f"/api/batches/{bid2}", headers=hdr(SC)).json()["duplicate"] == 1
    # intake, model calls stubbed. file a: 3 pages, file b: 2 pages. One title the rule knows, rest via classify.
    cat = V3.load_catalogue()
    title = next(v for v in cat["FACESHEET"]["title_variants"].split(" | ") if v.strip())
    ex = lambda **k: json.dumps({"uhid": "", "ip_number": "", "admission_date": "", "discharge_date": "", "printed_title": "", "is_blank": False, **k})
    order = [x for x in store.get_json(f"inbox/batches/{bid}/manifest.json")["files"] if x["status"] == "received"]
    sizes = {f["sha256"]: n for f, n in zip(order, (3 if order[0]["sha256"] == sha_a else 2, 2 if order[0]["sha256"] == sha_a else 3))}
    n_pages = sizes[order[0]["sha256"]]
    extracts = [ex(printed_title=title, uhid="UHID-000000", ip_number="IP1", admission_date="2026-12-01")] + \
               [ex(uhid="UHID-000000")] * (n_pages - 1) + [ex(uhid="UHID-000000"), ex(is_blank=True)][: sizes[order[1]["sha256"]]]
    classifies = ["noise {\"form_code\": \"DISCHARGE_SUMMARY\"}"] * 5
    summary = run_batch(store, bid, StubReader(extracts, classifies), workers=1)
    assert summary["pages"] == 5 and summary["documents"] == 2 and summary["duplicates"] == 0 and summary["files_processed"] == 2
    pages = [json.loads(l) for l in store.get_bytes(f"work/intake/{bid}/pages.jsonl").decode().splitlines()]
    assert pages[0]["decided_by"] == "title_rule" and pages[0]["form_code"] == "FACESHEET"
    assert all(p["decided_by"] == "gemini_only" for p in pages[1:])
    assert len(store.get_bytes(f"work/intake/{bid}/needs_second_read.jsonl").splitlines()) == 4
    assert store.exists(f"work/intake/{bid}/{sha_a}/p001.jpg")
    recs = [store.get_json(k) for k in store.list(f"filed/records/{bid}/")]
    assert len(recs) == 2 and all(r["uhid"] == "UHID-000000" and r["source_batch"] == bid and r["operator"] == SC for r in recs)
    m = store.get_json(f"inbox/batches/{bid}/manifest.json")
    assert sorted(f["status"] for f in m["files"]) == ["processed", "processed"]
    # reviewer view
    d = client.get(f"/api/review/batches/{bid}/documents", headers=hdr(RV)).json()
    assert len(d["documents"]) == 2 and d["documents"][0]["uhid_found"]
    assert client.get(f"/api/review/batches/{bid}/documents", headers=hdr(SC)).status_code == 403
    mine = client.get("/api/batches?mine=1", headers=hdr(SC)).json()["batches"]
    assert next(x for x in mine if x["batch_id"] == bid)["processed"] == 2
    assert client.get("/api/batches?mine=1", headers=hdr(OT)).json()["batches"] == []
    assert "/" in client.get("/").text and "Finish batch" in client.get("/").text


def ingest(store, bid, data):
    from upload import batches as B
    r = B.register_file(store, bid, {"sha256": H(data), "name": "d.pdf", "bytes": len(data), "content_type": "application/pdf"}, "o")
    store.fake_put(r["session_uri"], data); B.file_done(store, bid, H(data)); return H(data)


def test_intake_three_page_dummy_pdf_with_failures_flagged(store):
    from upload import batches as B
    m = B.create_batch(store, {"email": SC, "site": "EHRC"}); bid = m["batch_id"]
    sha = ingest(store, bid, make_pdf(3))
    class Flaky(StubReader):
        def extract(self, j): raise RuntimeError("boom")
    s = run_batch(store, bid, Flaky([], ['{"form_code": "FACESHEET"}'] * 3), workers=1)
    assert s["files_needs_attention"] == 1 and s["flags"].get("no_uhid") == 1
    assert store.get_json(f"inbox/batches/{bid}/manifest.json")["files"][0]["status"] == "needs_attention"


def test_bedrock_pass_completes_second_reads(store):
    from upload import batches as B
    from intake.bedrock_pass import run
    m = B.create_batch(store, {"email": SC, "site": "EHRC"}); bid = m["batch_id"]
    sha = ingest(store, bid, make_pdf(2))
    run_batch(store, bid, StubReader(['{"uhid":"UHID-000000"}'] * 2, ['{"form_code": "FACESHEET"}', '{"form_code": "FACESHEET"}']), workers=1)
    codes = V3.catalogue_prompt()[1]
    n = run(store, bid, lambda j: '{"form_code": "FACESHEET"}', None, codes)
    assert n == 2
    rec = store.get_json(store.list(f"filed/records/{bid}/")[0])
    assert rec["decided_by"] == "readers_agree" and rec["form_code"] == "FACESHEET"


def test_r1_reviewer_is_read_only_and_origin_and_close_once(client, store, triggered):   # defects 4, 7, 9
    bid = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    d = make_pdf(1, "r"); sha = H(d)
    body = {"sha256": sha, "name": "r.pdf", "bytes": len(d), "content_type": "application/pdf"}
    assert client.post(f"/api/batches/{bid}/files", json=body, headers=hdr(RV)).status_code == 403
    assert client.post(f"/api/batches/{bid}/files/{sha}/done", headers=hdr(RV)).status_code == 403
    assert client.post(f"/api/batches/{bid}/close", headers=hdr(RV)).status_code == 403
    assert client.post("/api/batches", json={}, headers=hdr(RV)).status_code == 403
    assert client.get(f"/api/batches/{bid}", headers=hdr(RV)).status_code == 200
    # session origin is the configured one, not the client's header
    j = client.post(f"/api/batches/{bid}/files", json=body, headers={**hdr(SC), "Origin": "https://evil.example"}).json()
    assert store.sessions[j["session_uri"]]["origin"] != "https://evil.example"
    store.fake_put(j["session_uri"], d); client.post(f"/api/batches/{bid}/files/{sha}/done", headers=hdr(SC))
    client.post(f"/api/batches/{bid}/close", headers=hdr(SC)); client.post(f"/api/batches/{bid}/close", headers=hdr(SC))
    assert triggered == [bid]


def test_r1_sha_rerun_merges_instead_of_overwriting(store):           # defect 5
    from upload import batches as B
    from intake.bedrock_pass import run
    bid = B.create_batch(store, {"email": SC, "site": "EHRC"})["batch_id"]
    a, b = ingest(store, bid, make_pdf(2, "a")), ingest(store, bid, make_pdf(2, "b"))
    ok = lambda n: StubReader(['{"uhid":"UHID-000000"}'] * n, ['{"form_code": "FACESHEET"}'] * n)
    run_batch(store, bid, ok(4), workers=1)
    run_batch(store, bid, ok(2), workers=1, only_sha=a)
    pages = [json.loads(l) for l in store.get_bytes(f"work/intake/{bid}/pages.jsonl").decode().splitlines()]
    assert len(pages) == 4 and {p["sha256"] for p in pages} == {a, b}
    assert len(store.get_bytes(f"work/intake/{bid}/needs_second_read.jsonl").splitlines()) == 4
    run(store, bid, lambda j: '{"form_code": "FACESHEET"}', None, V3.catalogue_prompt()[1])
    recs = [store.get_json(k) for k in store.list(f"filed/records/{bid}/")]
    assert len(recs) == 2 and all(r["decided_by"] == "readers_agree" for r in recs)


def test_r2_pages_jsonl_keeps_manifest_order(store):                  # N1
    from upload import batches as B
    bid = B.create_batch(store, {"email": SC, "site": "EHRC"})["batch_id"]
    shas = [ingest(store, bid, make_pdf(1, f"f{i}")) for i in range(8)]
    assert shas != sorted(shas)
    run_batch(store, bid, StubReader(['{"uhid":"UHID-000000"}'] * 8, ['{"form_code": "FACESHEET"}'] * 8), workers=1)
    run_batch(store, bid, StubReader(['{"uhid":"UHID-000000"}'], ['{"form_code": "FACESHEET"}']), workers=1, only_sha=shas[3])
    for name in ("pages.jsonl", "needs_second_read.jsonl"):
        rows = [json.loads(l) for l in store.get_bytes(f"work/intake/{bid}/{name}").decode().splitlines()]
        assert [r["sha256"] for r in rows] == shas


def test_r2_origin_allowlist_and_fail_closed(store):                  # N3, 7
    from fastapi.testclient import TestClient
    from upload.app import create_app
    from tests.conftest import FakeGoogle
    mk = lambda **k: TestClient(create_app(store=store, oauth=FakeGoogle().oauth(), trigger=lambda b: True, **k), base_url="https://svc.example.test", headers={"X-Requested-With": "mrd"})
    d = make_pdf(1, "o"); body = {"sha256": H(d), "name": "o.pdf", "bytes": len(d), "content_type": "application/pdf"}
    def sess(c, origin=None):
        bid = c.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
        h = {**hdr(SC), **({"Origin": origin} if origin else {})}
        r = c.post(f"/api/batches/{bid}/files", json=body, headers=h)
        return r, (store.sessions[r.json()["session_uri"]]["origin"] if r.status_code == 200 else None)
    c = mk(service_origins=["https://svc.example.test", "http://localhost:8080"])
    assert sess(c, "http://localhost:8080")[1] == "http://localhost:8080"
    assert sess(c, "https://evil.example")[1] == "https://svc.example.test"
    assert sess(c)[1] == "https://svc.example.test"
    r, _ = sess(mk(service_origins=[]))
    assert r.status_code == 503
    dev = mk(service_origins=[], dev_trust=True)                    # dev mode adds the gcloud-proxy origin, and only then
    bid = dev.post("/api/batches", json={}, headers={"X-Dev-Email": SC}).json()["batch_id"]
    j = dev.post(f"/api/batches/{bid}/files", json=body, headers={"X-Dev-Email": SC, "Origin": "http://localhost:8080"}).json()
    assert store.sessions[j["session_uri"]]["origin"] == "http://localhost:8080"


def test_v131_unknown_titles_written_to_batch_result(store):
    from upload import batches as B
    bid = B.create_batch(store, {"email": SC, "site": "EHRC"})["batch_id"]
    sha = ingest(store, bid, make_pdf(3, "u"))
    ex = lambda t: json.dumps({"uhid": "UHID-000000", "printed_title": t})
    known = next(v for v in V3.load_catalogue()["FACESHEET"]["title_variants"].split(" | ") if v.strip())
    reader = StubReader([ex("Brand New Gap Form"), ex(known), ex("Consent")], ['{"form_code": "FACESHEET"}'] * 2 + ['{"form_code": "FACESHEET"}'])
    summary = run_batch(store, bid, reader, workers=1)
    rows = [json.loads(l) for l in store.get_bytes(f"work/intake/{bid}/unknown_titles.jsonl").decode().splitlines()]
    assert [(r["page_id"], r["unknown_title"]) for r in rows] == [(f"{sha}_p001", "Brand New Gap Form"), (f"{sha}_p003", "Consent")]
    assert summary["unknown_titles"] == 2
    pages = [json.loads(l) for l in store.get_bytes(f"work/intake/{bid}/pages.jsonl").decode().splitlines()]
    assert [p["unknown_title"] for p in pages] == [True, False, True]
    assert pages[2]["decided_by"] == "gemini_only"                 # bare Consent did not decide the form
