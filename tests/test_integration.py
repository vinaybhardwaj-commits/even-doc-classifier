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
    assert client.get("/api/me", headers=hdr("nobody@example.test")).status_code == 403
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
    extracts = [ex(printed_title=title, uhid="UHID 00000000", ip_number="IP1", admission_date="2026-12-01")] + \
               [ex(uhid="00000000")] * (n_pages - 1) + [ex(uhid="00000000"), ex(is_blank=True)][: sizes[order[1]["sha256"]]]
    classifies = ["noise {\"form_code\": \"DISCHARGE_SUMMARY\"}"] * 5
    summary = run_batch(store, bid, StubReader(extracts, classifies), workers=1)
    assert summary["pages"] == 5 and summary["documents"] == 2 and summary["duplicates"] == 0 and summary["files_processed"] == 2
    pages = [json.loads(l) for l in store.get_bytes(f"work/intake/{bid}/pages.jsonl").decode().splitlines()]
    assert pages[0]["decided_by"] == "title_rule" and pages[0]["form_code"] == "FACESHEET"
    assert all(p["decided_by"] == "gemini_only" for p in pages[1:])
    assert len(store.get_bytes(f"work/intake/{bid}/needs_second_read.jsonl").splitlines()) == 4
    assert store.exists(f"work/intake/{bid}/{sha_a}/p001.jpg")
    recs = [store.get_json(k) for k in store.list(f"filed/records/{bid}/")]
    assert len(recs) == 2 and all(r["uhid"] == "00000000" and r["source_batch"] == bid and r["operator"] == SC for r in recs)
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


def test_intake_three_page_dummy_pdf_with_failures_flagged(store):
    from upload import batches as B
    m = B.create_batch(store, {"email": SC, "site": "EHRC"}); bid = m["batch_id"]
    data = make_pdf(3); sha = H(data)
    B.register_file(store, bid, {"sha256": sha, "name": "d.pdf", "bytes": len(data), "content_type": "application/pdf"}, "o")
    store.put_bytes(f"inbox/objects/{sha}.pdf", data); B.file_done(store, bid, sha)
    class Flaky(StubReader):
        def extract(self, j): raise RuntimeError("boom")
    s = run_batch(store, bid, Flaky([], ['{"form_code": "FACESHEET"}'] * 3), workers=1)
    assert s["files_needs_attention"] == 1 and s["flags"].get("no_uhid") == 1
    assert store.get_json(f"inbox/batches/{bid}/manifest.json")["files"][0]["status"] == "needs_attention"


def test_bedrock_pass_completes_second_reads(store):
    from upload import batches as B
    from intake.bedrock_pass import run
    m = B.create_batch(store, {"email": SC, "site": "EHRC"}); bid = m["batch_id"]
    data = make_pdf(2); sha = H(data)
    B.register_file(store, bid, {"sha256": sha, "name": "d.pdf", "bytes": len(data), "content_type": "application/pdf"}, "o")
    store.put_bytes(f"inbox/objects/{sha}.pdf", data); B.file_done(store, bid, sha)
    run_batch(store, bid, StubReader(['{"uhid":"00000000"}'] * 2, ['{"form_code": "FACESHEET"}', '{"form_code": "FACESHEET"}']), workers=1)
    codes = V3.catalogue_prompt()[1]
    n = run(store, bid, lambda j: '{"form_code": "FACESHEET"}', None, codes)
    assert n == 2
    rec = store.get_json(store.list(f"filed/records/{bid}/")[0])
    assert rec["decided_by"] == "readers_agree" and rec["form_code"] == "FACESHEET"
