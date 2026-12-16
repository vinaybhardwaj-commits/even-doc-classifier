"""Drive-folder upload: server endpoint for already-uploaded ids, source_path provenance, and the browser logic (node)."""
import hashlib, os, re, shutil, subprocess, pytest
from mrdcommon.store import MemoryStore
from upload import batches as B
from tests.mrd.conftest import hdr, H

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SC, RV = "scan@example.test", "rev@example.test"


def _upload(client, bid, data, name="a.pdf", **extra):
    sha = H(data)
    r = client.post(f"/api/batches/{bid}/files", json={"sha256": sha, "name": name, "bytes": len(data), "content_type": "application/pdf", **extra}, headers=hdr(SC)).json()
    if not r["duplicate"]:
        client.app.state.store.fake_put(r["session_uri"], data)
        assert client.post(f"/api/batches/{bid}/files/{sha}/done", headers=hdr(SC)).json()["status"] == "received"
    return sha, r


def test_known_endpoint_reports_only_promoted_or_mirrored(client, store):
    bid = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    a = _upload(client, bid, b"%PDF-1.4 one")[0]
    mirrored = H(b"in the mirror"); store.other(B.MIRROR_BUCKET).put_bytes(f"objects/{mirrored}.pdf", b"x")
    fresh = H(b"never seen")
    store.put_json(f"inbox/claims/{H(b'half')}.json", {"batch_id": bid, "promoted": False})      # unpromoted claim is NOT uploaded
    r = client.post("/api/files/known", json={"sha256": [a, mirrored, fresh, a.upper(), H(b"half")]}, headers=hdr(SC))
    assert r.status_code == 200 and sorted(r.json()["known"]) == sorted([a, mirrored])


def test_known_endpoint_validation_and_roles(client):
    assert client.post("/api/files/known", json={"sha256": ["nope"]}, headers=hdr(SC)).status_code == 400
    assert client.post("/api/files/known", json={"sha256": ["0" * 64] * (B.KNOWN_MAX + 1)}, headers=hdr(SC)).status_code == 400
    assert client.post("/api/files/known", json={}, headers=hdr(SC)).status_code == 400
    assert client.post("/api/files/known", json={"sha256": []}, headers=hdr(SC)).json() == {"known": []}
    assert client.post("/api/files/known", json={"sha256": []}, headers=hdr(RV)).status_code == 403     # reviewers cannot upload
    assert client.post("/api/files/known", json={"sha256": []}, headers={"X-Requested-With": "mrd"}).status_code == 401
    assert client.post("/api/files/known", json={"sha256": []}, headers={**hdr(SC), "X-Requested-With": ""}).status_code == 403   # CSRF header


def test_source_path_is_stored_as_provenance_and_not_exposed(client, store):
    bid = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    sha, _ = _upload(client, bid, b"%PDF-1.4 two", source_path="DRIVE/box 1/scan\x00 001.pdf")
    f = store.get_json(B.mkey(bid))["files"][0]
    assert f["source_path"] == "DRIVE/box 1/scan 001.pdf" and f["sha256"] == sha
    assert "source_path" not in client.get(f"/api/batches/{bid}", headers=hdr(SC)).json()["files"][0]
    assert B.clean_source_path("x" * 900) == "x" * 500 and B.clean_source_path(5) is None and B.clean_source_path("  ") is None


def test_register_without_source_path_is_unchanged(client, store):
    bid = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    _upload(client, bid, b"%PDF-1.4 three")
    assert "source_path" not in store.get_json(B.mkey(bid))["files"][0]


def test_pipeline_never_reads_folder_or_file_names():
    """V's ruling: source_path (and original_name) are provenance only; nothing in intake/mrd may read them."""
    for d in ("intake", "mrd", "mrdcommon"):
        for dp, _, fs in os.walk(os.path.join(ROOT, d)):
            for f in fs:
                if f.endswith(".py"):
                    src = open(os.path.join(dp, f)).read()
                    assert "source_path" not in src and "original_name" not in src, os.path.join(dp, f)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_browser_logic_under_node():
    r = subprocess.run(["node", "--test", os.path.join(ROOT, "tests/js/drive.test.js")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]


def test_page_wiring_has_no_inline_handlers_and_loads_drive_js():
    html = open(os.path.join(ROOT, "upload/static/index.html")).read()
    assert 'webkitdirectory' in html and 'id="go"' in html and "Upload all" in html and 'src="/static/drive.js"' in html
    assert html.index("drive.js") < html.index("app.js")


def _pending_file(client, store, bid, data):
    sha = H(data)
    r = client.post(f"/api/batches/{bid}/files", json={"sha256": sha, "name": "a.pdf", "bytes": len(data), "content_type": "application/pdf"}, headers=hdr(SC)).json()
    store.fake_put(r["session_uri"], data)
    return sha


def test_close_marks_unfinished_files_failed_not_uploading(client, store, triggered):
    bid = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    _upload(client, bid, b"%PDF-1.4 ok one")
    sha = _pending_file(client, store, bid, b"%PDF-1.4 never finished")
    client.post(f"/api/batches/{bid}/close", headers=hdr(SC))
    st = {f["sha256"]: f["status"] for f in store.get_json(B.mkey(bid))["files"]}
    assert st[sha] == "failed" and "uploading" not in st.values()


def test_late_done_on_closed_batch_is_queued_and_triggers_intake(client, store, triggered):
    bid = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    _upload(client, bid, b"%PDF-1.4 ok one")
    sha = _pending_file(client, store, bid, b"%PDF-1.4 late arrival")
    client.post(f"/api/batches/{bid}/close", headers=hdr(SC))
    assert triggered == [bid]
    r = client.post(f"/api/batches/{bid}/files/{sha}/done", headers=hdr(SC)).json()
    assert r == {"status": "received"} and triggered == [bid] and triggered.late == [(bid, sha)]   # that file only, never the whole batch
    assert store.get_json(f"work/queue/{bid}/{sha}.json")["sha256"] == sha
    client.post(f"/api/batches/{bid}/files/{sha}/done", headers=hdr(SC))      # repeat: no second trigger
    assert triggered.late == [(bid, sha)]


def test_retry_failed_goes_to_a_fresh_batch(client, store, triggered):
    bid = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    data = b"%PDF-1.4 retried"
    sha = _pending_file(client, store, bid, data)
    client.post(f"/api/batches/{bid}/close", headers=hdr(SC))
    assert client.post(f"/api/batches/{bid}/files", json={"sha256": sha, "name": "a.pdf", "bytes": len(data), "content_type": "application/pdf"}, headers=hdr(SC)).status_code == 409
    b2 = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    _upload(client, b2, data)
    assert client.post(f"/api/batches/{b2}/close", headers=hdr(SC)).json()["job_started"] is True


def test_intake_skips_closed_incomplete_file_so_retry_batch_owns_it(client, store):
    from intake.pipeline import run_batch
    from tests.mrd.conftest import StubReader
    bid = client.post("/api/batches", json={}, headers=hdr(SC)).json()["batch_id"]
    from tests.mrd.conftest import make_pdf
    data = make_pdf(1, "failed at close")
    sha = _pending_file(client, store, bid, data)
    client.post(f"/api/batches/{bid}/close", headers=hdr(SC))
    store.put_bytes(f"inbox/objects/{sha}.pdf", data)                       # batch B promoted it (Retry failed)
    import json
    run_batch(store, bid, StubReader([json.dumps({"uhid": "UHID-000000", "printed_title": ""})], ['{"form_code": "FACESHEET"}']), workers=1)
    m = store.get_json(B.mkey(bid))
    assert [f["status"] for f in m["files"]] == ["failed"] and not store.list(f"filed/records/{bid}/")


def test_late_intake_is_single_file_and_idempotent(store):
    import json
    from intake.pipeline import run_batch
    from tests.mrd.conftest import StubReader, make_pdf

    class Count(StubReader):
        n = 0
        def extract(self, j):
            Count.n += 1
            return json.dumps({"uhid": "UHID-000000", "printed_title": ""})
        def classify(self, j):
            return json.dumps({"form_code": "FACESHEET"})
    bid = "b-late"
    a, b = make_pdf(1, "late a"), make_pdf(1, "late b")
    sa, sb = H(a), H(b)
    for s_, d in ((sa, a), (sb, b)):
        store.put_bytes(f"inbox/objects/{s_}.pdf", d)
    store.put_json(B.mkey(bid), {"batch_id": bid, "operator": "o", "site": "EHRC", "closed_at": "x",
                                 "files": [{"sha256": s_, "ext": "pdf", "status": "received"} for s_ in (sa, sb)]})
    run_batch(store, bid, Count([], []), workers=1, only_sha=sa, once=True)
    n1 = Count.n
    run_batch(store, bid, Count([], []), workers=1, only_sha=sa, once=True)   # repeat/concurrent late trigger: no reprocessing
    assert Count.n == n1 and n1 > 0
    st = {f["sha256"]: f["status"] for f in store.get_json(B.mkey(bid))["files"]}
    assert st[sa] in ("processed", "needs_attention") and st[sb] == "received"
