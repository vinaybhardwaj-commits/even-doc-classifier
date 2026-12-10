"""Adversarial tests for classifier/ingest/format_router.py (refuter, commit 137df77).

Plain tests pin behaviour that already holds. Tests marked xfail(strict=True) are findings:
they assert the safe behaviour, fail on the current code, and will flip to XPASS (an error) once fixed.
All fixtures are synthetic.
"""
import hashlib, io, json, os, sys, time, zipfile
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fitz
from PIL import Image
from classifier.ingest import format_router as fr


def sha(d): return hashlib.sha256(d).hexdigest()
def go(data, kind): return fr.route(data, kind, sha(data))


def png(im):
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()


def zip_bytes(members, method=zipfile.ZIP_DEFLATED):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", method) as z:
        for n, d in members:
            z.writestr(n, d)
    return b.getvalue()


def write_objects(tmp_path, items):
    objs = tmp_path / "objs"; objs.mkdir(exist_ok=True)
    man = tmp_path / "m.jsonl"
    with open(man, "w") as m:
        for d, k in items:
            (objs / sha(d)).write_bytes(d)
            m.write(json.dumps({"sha256": sha(d), "kind": k}) + "\n")
    return man, objs


# ------------------------------------------------------------------ holds today
def test_tiff_second_frame_bomb_is_refused():
    b = io.BytesIO()
    Image.new("1", (10, 10)).save(b, "TIFF", save_all=True, compression="group4",
                                  append_images=[Image.new("1", (20000, 20000))])
    r = go(b.getvalue(), "tiff")
    assert r.pages == [] and r.quarantine["reason"] == "image_too_large"


def test_owner_password_only_pdf_still_renders():
    d = fitz.open(); d.new_page().insert_text((72, 72), "x")
    data = d.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="",
                     permissions=fitz.PDF_PERM_PRINT)
    r = go(data, "pdf")
    assert r.quarantine is None and len(r.pages) == 1


def test_degenerate_pdf_pages_do_not_crash():
    for w, h in ((0.01, 0.01), (14400, 1)):
        d = fitz.open(); d.new_page(width=w, height=h)
        r = go(d.tobytes(), "pdf")
        assert r.quarantine is not None or all(max(p.width, p.height) <= 2000 for p in r.pages)


def test_zip_with_lying_sizes_is_bounded():
    data = bytearray(zip_bytes([("a.bin", b"\0" * (50 * 1024 * 1024))]))
    cd = data.rfind(b"PK\x01\x02")
    data[cd + 24:cd + 28] = (10).to_bytes(4, "little")   # central dir says 10 bytes
    data[22:26] = (10).to_bytes(4, "little")             # local header too
    t = time.time(); r = go(bytes(data), "zip_or_office")
    assert time.time() - t < 5 and r.quarantine["reason"] == "archive"


def test_nested_zip_not_recursed_and_names_not_leaked():
    inner = zip_bytes([("RAJESH_KUMAR_MRI.pdf", b"%PDF-1.4 x")])
    r = go(zip_bytes([("Patient Rajesh Kumar UH99887766.zip", inner)]), "zip_or_office")
    q = json.dumps(r.quarantine)
    assert r.quarantine["detail"]["listing"][0]["kind"] == "zip_or_office"
    assert "Rajesh" not in q and "RAJESH" not in q and "99887766" not in q


def test_dicom_only_allowed_tags():
    pydicom = pytest.importorskip("pydicom")
    from pydicom.dataset import FileDataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian
    meta = FileMetaDataset(); meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.MediaStorageSOPClassUID = "1.2.3"; meta.MediaStorageSOPInstanceUID = "1.2.3.4"
    ds = FileDataset("x", {}, file_meta=meta, preamble=b"\0" * 128)
    ds.PatientName = "Zz^Leaky"; ds.PatientID = "UH55554444"; ds.InstitutionName = "LeakHosp"
    ds.StudyDescription = "LeakStudy"; ds.Modality = "CT"; ds.Rows = 4; ds.Columns = 5
    ds.add_new(0x00091010, "LO", "LeakPrivate")
    b = io.BytesIO(); ds.save_as(b, enforce_file_format=True)
    r = go(b.getvalue(), "dicom")
    assert r.quarantine["detail"] == {"modality": "CT", "rows": 4, "columns": 5}
    assert "Leak" not in json.dumps(r.quarantine) and "5555" not in json.dumps(r.quarantine)


def test_unhashable_kind_is_router_error_not_crash():
    assert fr.route(b"abc", {"x": 1}, "0" * 64).quarantine["reason"] == "router_error"


def test_hard_worker_crash_isolated_no_duplicates(tmp_path, monkeypatch):
    items = [(f"obj{i}".encode(), "unknown") for i in range(10)]
    bad = sha(items[3][0])
    real = fr.route
    def boom(data, kind, s):
        if s == bad:
            os._exit(9)   # simulates segfault / OOM kill inside the worker
        return real(data, kind, s)
    monkeypatch.setattr(fr, "route", boom)   # inherited by forked workers
    man, objs = write_objects(tmp_path, items)
    out = tmp_path / "out"
    fr.run(str(man), str(objs), str(out), workers=3)
    rows = [json.loads(l) for l in open(out / "route.jsonl")]
    shas = [r["sha256"] for r in rows]
    assert len(shas) == len(set(shas)) == 10
    by = {r["sha256"]: r for r in rows}
    assert by[bad]["quarantine"]["reason"] == "worker_crash"
    assert all(by[sha(d)]["quarantine"]["reason"] == "unknown" for d, _ in items if sha(d) != bad)


def test_output_files_are_sha_and_index_only(tmp_path):
    d = fitz.open()
    for _ in range(2):
        d.new_page()
    items = [(d.tobytes(), "pdf"), (png(Image.new("RGB", (20, 20))), "png")]
    man, objs = write_objects(tmp_path, items)
    out = tmp_path / "out"
    fr.run(str(man), str(objs), str(out), workers=2)
    names = sorted(os.listdir(out / "pages"))
    import re
    assert names and all(re.fullmatch(r"[0-9a-f]{64}_\d{4}\.png", n) for n in names)


# ------------------------------------------------------------------ findings (xfail strict)
@pytest.mark.xfail(strict=True, reason="MAJOR: one manifest row with a non-string sha256 crashes the whole run (run() line 291)")
def test_bad_manifest_row_does_not_kill_run(tmp_path):
    good = b"hello"
    man, objs = write_objects(tmp_path, [(good, "unknown")])
    man.write_text(json.dumps({"sha256": ["x"], "kind": "pdf"}) + "\n" + man.read_text())
    fr.run(str(man), str(objs), str(tmp_path / "out"), workers=1)
    rows = [json.loads(l) for l in open(tmp_path / "out" / "route.jsonl")]
    assert sha(good) in {r["sha256"] for r in rows if isinstance(r["sha256"], str)}


@pytest.mark.xfail(strict=True, reason="MAJOR: no per-object timeout; a hung render blocks fut.result() forever")
def test_hung_object_times_out(tmp_path, monkeypatch):
    real = fr.route
    def slow(data, kind, s):
        if data == b"hang":
            time.sleep(12)
        return real(data, kind, s)
    monkeypatch.setattr(fr, "route", slow)
    man, objs = write_objects(tmp_path, [(b"hang", "unknown"), (b"ok", "unknown")])
    fr.run(str(man), str(objs), str(tmp_path / "out"), workers=2)
    rows = {json.loads(l)["sha256"]: json.loads(l) for l in open(tmp_path / "out" / "route.jsonl")}
    assert "timeout" in rows[sha(b"hang")]["quarantine"]["reason"]


@pytest.mark.xfail(strict=True, reason="MAJOR: images between PIL's warn (89.5M px) and error (179M px) limits are fully decoded")
def test_decompression_bomb_warning_band_refused():
    data = png(Image.new("1", (9500, 9500)))   # ~12 KB file, 90M px; ~0.8 GB RSS to decode+convert
    assert len(data) < 100_000
    r = go(data, "png")
    assert r.pages == [] and r.quarantine["reason"] == "image_too_large"


@pytest.mark.xfail(strict=True, reason="MAJOR: 16-bit greyscale (I;16) is clipped by convert('RGB'): page comes out ~all white")
def test_16bit_greyscale_not_washed_out():
    grad = Image.linear_gradient("L").resize((256, 256)).point(lambda v: v * 256, "I").convert("I;16")
    r = go(png(grad), "png")
    h = Image.open(io.BytesIO(r.pages[0].png_bytes)).convert("L").histogram()
    assert h[255] / sum(h) < 0.5


@pytest.mark.xfail(strict=True, reason="MINOR: EXIF Orientation ignored; phone photos reach the classifier rotated")
def test_exif_orientation_applied():
    b = io.BytesIO(); ex = Image.Exif(); ex[0x0112] = 6
    Image.new("RGB", (400, 200), "red").save(b, "JPEG", exif=ex)
    p = go(b.getvalue(), "jpeg").pages[0]
    assert (p.width, p.height) == (200, 400)


@pytest.mark.xfail(strict=True, reason="MINOR: torn last line in route.jsonl swallows the next appended row on resume")
def test_resume_after_torn_write_keeps_jsonl_valid(tmp_path):
    man, objs = write_objects(tmp_path, [(b"hello", "unknown")])
    out = tmp_path / "out"; out.mkdir()
    (out / "route.jsonl").write_text('{"sha256": "' + "c" * 64 + '", "ki')
    fr.run(str(man), str(objs), str(out), workers=1)
    for line in open(out / "route.jsonl"):
        json.loads(line)


@pytest.mark.xfail(strict=True, reason="MINOR: highly compressible docx is labelled zip_bomb, office check runs after ratio check")
def test_compressible_docx_still_office():
    data = zip_bytes([("[Content_Types].xml", "<x/>"), ("word/document.xml", "<w>" + " " * 5_000_000 + "</w>")])
    assert go(data, "zip_or_office").quarantine["reason"] == "office_document"


@pytest.mark.xfail(strict=True, reason="MINOR: kind is not re-checked against bytes; PIL opens any format it knows")
def test_kind_content_mismatch_flagged():
    r = go(png(Image.new("RGB", (10, 10))), "jpeg")
    assert r.quarantine is not None or "kind_mismatch" in r.flags
