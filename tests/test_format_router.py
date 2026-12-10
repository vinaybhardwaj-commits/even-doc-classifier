import hashlib, io, json, os, sys, zipfile
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fitz
from PIL import Image
from classifier.ingest import format_router as fr


def pdf_bytes(n=1, w=595, h=842):
    d = fitz.open()
    for i in range(n):
        p = d.new_page(width=w, height=h); p.insert_text((72, 72), f"page {i}")
    return d.tobytes()


def reportlab_pdf():
    from reportlab.pdfgen import canvas
    b = io.BytesIO(); c = canvas.Canvas(b); c.drawString(100, 700, "hello"); c.save()
    return b.getvalue()


def img_bytes(fmt, size=(300, 200), **kw):
    b = io.BytesIO(); Image.new("RGB", size, (200, 30, 30)).save(b, fmt, **kw); return b.getvalue()


def sha(d): return hashlib.sha256(d).hexdigest()


def go(data, kind):
    return fr.route(data, kind, sha(data))


def test_pdf_pages_and_size_cap():
    r = go(pdf_bytes(3), "pdf")
    assert r.quarantine is None and [p.index for p in r.pages] == [0, 1, 2]
    assert r.pages[0].png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    assert max(r.pages[0].width, r.pages[0].height) <= 2000
    assert abs(r.pages[0].height - 842 * 150 / 72) < 3
    big = go(pdf_bytes(1, 3000, 4000), "pdf")
    assert max(big.pages[0].width, big.pages[0].height) == 2000


def test_reportlab_pdf():
    assert len(go(reportlab_pdf(), "pdf").pages) == 1


def test_encrypted_pdf():
    d = fitz.open(); d.new_page()
    data = d.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    assert go(data, "pdf").quarantine["reason"] == "encrypted_pdf"


def test_broken_and_zero_page_pdf():
    assert go(b"%PDF-1.4 garbage not a pdf", "pdf").quarantine["reason"] == "pdf_open_failed"
    objs = [b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"]
    body = objs[0]; off = [body.index(b"1 0 obj"), body.index(b"2 0 obj")]
    xref = len(body)
    body += b"xref\n0 3\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in off)
    body += b"trailer<</Size 3/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % xref
    assert go(body, "pdf").quarantine["reason"] == "zero_pages"


def test_too_many_pages():
    r = go(pdf_bytes(401, 50, 50), "pdf")
    assert r.quarantine["reason"] == "too_many_pages" and r.pages == []
    assert go(pdf_bytes(400, 50, 50), "pdf").quarantine is None


def test_empty_render_quarantined(monkeypatch):
    class P:
        width = height = 1
        def tobytes(self, f): return b""
    monkeypatch.setattr(fitz.Page, "get_pixmap", lambda self, **k: P())
    assert go(pdf_bytes(1), "pdf").quarantine["reason"] == "empty_render"


def test_raster_kinds():
    for fmt, kind in (("JPEG", "jpeg"), ("PNG", "png"), ("BMP", "bmp"), ("GIF", "gif"), ("TIFF", "tiff")):
        r = go(img_bytes(fmt), kind)
        assert r.quarantine is None and len(r.pages) == 1 and r.pages[0].width == 300, kind
    r = go(img_bytes("JPEG", (5000, 1000)), "jpeg")
    assert r.pages[0].width == 2000


def test_multiframe_tiff():
    ims = [Image.new("RGB", (80, 60), c) for c in ("red", "green", "blue")]
    b = io.BytesIO(); ims[0].save(b, "TIFF", save_all=True, append_images=ims[1:])
    r = go(b.getvalue(), "tiff")
    assert [p.index for p in r.pages] == [0, 1, 2]


def test_animated_gif_first_frame_only():
    ims = [Image.new("RGB", (40, 40), c) for c in ("red", "green", "blue")]
    b = io.BytesIO(); ims[0].save(b, "GIF", save_all=True, append_images=ims[1:])
    r = go(b.getvalue(), "gif")
    assert len(r.pages) == 1 and "animated" in r.flags


def test_heic_without_support(monkeypatch):
    monkeypatch.setitem(sys.modules, "pillow_heif", None)  # makes import fail
    assert go(b"\x00\x00\x00\x18ftypheic" + b"\0" * 40, "heic").quarantine["reason"] == "heic_unsupported"


def test_heic_garbage_with_support_quarantines():
    r = go(b"\x00\x00\x00\x18ftypheic" + b"\0" * 40, "heic")
    assert r.pages == [] and r.quarantine["reason"] in ("image_open_failed", "heic_unsupported")


def test_truncated_image():
    assert go(img_bytes("PNG")[:50], "png").quarantine["reason"] == "image_open_failed"


def make_docx():
    import docx
    d = docx.Document(); d.add_paragraph("secret text"); b = io.BytesIO(); d.save(b); return b.getvalue()


def test_docx_not_extracted():
    r = go(make_docx(), "zip_or_office")
    q = r.quarantine
    assert q["reason"] == "office_document" and q["detail"]["office_kind"] == "docx"
    assert q["detail"]["members"] > 3 and q["detail"]["embedded_images"] == 0
    assert "secret text" not in json.dumps(q)


def test_xlsx_pptx_by_members():
    for pre, kind in (("xl/workbook.xml", "xlsx"), ("ppt/presentation.xml", "pptx")):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("[Content_Types].xml", "<x/>"); z.writestr(pre, "<x/>"); z.writestr(pre.split("/")[0] + "/media/a.png", "x")
        d = go(b.getvalue(), "zip_or_office").quarantine["detail"]
        assert d["office_kind"] == kind and d["embedded_images"] == 1


def test_plain_zip_listing_hashes_names():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("Patient John Doe.pdf", pdf_bytes()); z.writestr("x.bin", b"\x01\x02")
    q = go(b.getvalue(), "zip_or_office").quarantine
    assert q["reason"] == "archive" and q["detail"]["members"] == 2
    assert [m["kind"] for m in q["detail"]["listing"]] == ["pdf", "unknown"]
    assert "John" not in json.dumps(q)


def test_zip_bomb():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("zeros", b"\0" * (5 * 1024 * 1024))
    assert go(b.getvalue(), "zip_or_office").quarantine["reason"] == "zip_bomb"


def test_corrupt_zip():
    assert go(b"PK\x03\x04junk", "zip_or_office").quarantine["reason"] == "zip_open_failed"


def test_plain_quarantine_kinds():
    for k in ("ole_office", "rar", "7z", "mp4_like", "unknown"):
        assert go(b"abc", k).quarantine["reason"] == k
    assert go(b"", "empty").quarantine["reason"] == "empty"
    assert go(b"", "pdf").quarantine["reason"] == "empty"
    assert go(os.urandom(500), "unknown").quarantine["reason"] == "unknown"
    assert go(b"abc", "somethingnew").quarantine["reason"] == "unknown"


def test_dicom_records_only_modality_and_size():
    import pydicom
    from pydicom.dataset import FileDataset, FileMetaDataset
    meta = FileMetaDataset(); meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.7"; meta.MediaStorageSOPInstanceUID = "1.2.3"
    ds = FileDataset(None, {}, file_meta=meta, preamble=b"\0" * 128)
    ds.PatientName = "Doe^Jane"; ds.PatientID = "UH123456"; ds.Modality = "CR"; ds.Rows = 512; ds.Columns = 256
    b = io.BytesIO(); pydicom.dcmwrite(b, ds, enforce_file_format=True)
    q = go(b.getvalue(), "dicom").quarantine
    assert q["reason"] == "dicom" and q["detail"] == {"modality": "CR", "rows": 512, "columns": 256}
    assert "Doe" not in json.dumps(q) and "UH123456" not in json.dumps(q)


def test_cli_resumable_and_safe(tmp_path):
    objs, out = tmp_path / "objs", tmp_path / "out"; objs.mkdir()
    items = [(pdf_bytes(2), "pdf"), (img_bytes("PNG"), "png"), (b"", "empty"), (os.urandom(64), "unknown")]
    man = tmp_path / "m.jsonl"
    with open(man, "w") as m:
        for d, k in items:
            (objs / sha(d)).write_bytes(d); m.write(json.dumps({"sha256": sha(d), "kind": k, "name": "../../evil.pdf"}) + "\n")
        m.write(json.dumps({"sha256": "../../etc/passwd", "kind": "pdf"}) + "\n")
        m.write(json.dumps({"sha256": "a" * 64, "kind": "pdf"}) + "\n")
    fr.main([str(man), str(objs), str(out), "--workers", "2"])
    rows = {json.loads(l)["sha256"]: json.loads(l) for l in open(out / "route.jsonl")}
    assert len(rows) == 6
    s0 = sha(items[0][0])
    assert len(rows[s0]["pages"]) == 2 and (out / "pages" / f"{s0}_0001.png").exists()
    assert rows["../../etc/passwd"]["quarantine"]["reason"] == "bad_sha"
    assert rows["a" * 64]["quarantine"]["reason"] == "object_missing"
    before = (out / "route.jsonl").read_text()
    fr.main([str(man), str(objs), str(out), "--workers", "2"])
    assert (out / "route.jsonl").read_text() == before


def test_cli_sha_mismatch(tmp_path):
    objs, out = tmp_path / "o", tmp_path / "out"; objs.mkdir()
    s = "b" * 64; (objs / s).write_bytes(b"hello")
    man = tmp_path / "m.jsonl"; man.write_text(json.dumps({"sha256": s, "kind": "unknown"}) + "\n")
    fr.main([str(man), str(objs), str(out), "--workers", "1"])
    assert json.loads(open(out / "route.jsonl").readline())["quarantine"]["reason"] == "sha_mismatch"


def test_zip_listing_has_no_name_derived_fields():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("NAME_UH123.pdf", pdf_bytes())
    m = go(b.getvalue(), "zip_or_office").quarantine["detail"]["listing"][0]
    assert set(m) == {"size", "kind"}


def test_pages_streamed_to_disk_not_held(tmp_path):
    fr._sink = lambda p: (tmp_path / f"{p.index}.png").write_bytes(p.png_bytes)
    try:
        r = go(pdf_bytes(3), "pdf")
    finally:
        fr._sink = None
    assert len(r.pages) == 3 and all(p.png_bytes == b"" for p in r.pages)
    assert len(list(tmp_path.glob("*.png"))) == 3
