"""Format router for untrusted vendor uploads.

route(data, kind, sha256) -> RouteResult: page PNGs for the classifier, or a quarantine record.
`kind` is the magic-byte sniff from even-mrd's mirror. File names and extensions are never used.
Archives are never extracted to disk. DICOM: only Modality, Rows, Columns are ever read.

CLI: python -m classifier.ingest.format_router <manifest.jsonl> <objects_dir> <out_dir> [--workers 6]
"""
import argparse, glob, hashlib, io, json, multiprocessing as mp, os, re, sys, time, warnings, zipfile
from multiprocessing import connection as mpc
from dataclasses import dataclass, field
from typing import Optional

DPI = 150
MAX_SIDE = 2000
MAX_PAGES = 400
MAX_UNCOMPRESSED = 2 * 1024 ** 3
MAX_RATIO = 100
MAX_LISTING = 5000
MAX_IMAGE_PIXELS = 60_000_000
OBJECT_TIMEOUT = 300  # seconds per object
RASTER_FORMATS = {"jpeg": "JPEG", "png": "PNG", "gif": "GIF", "bmp": "BMP", "tiff": "TIFF"}
_sink = None  # set inside a worker: callable(PageOut) that writes each page to disk as it renders
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
IMG_KINDS = {"jpeg", "png", "gif", "bmp", "tiff", "heic"}
PLAIN_QUARANTINE = {"ole_office", "rar", "7z", "dicom", "mp4_like", "unknown", "empty"}


@dataclass
class PageOut:
    index: int
    png_bytes: bytes
    width: int
    height: int


@dataclass
class RouteResult:
    pages: list = field(default_factory=list)
    quarantine: Optional[dict] = None
    flags: list = field(default_factory=list)


def _q(reason, detail=None, flags=None):
    return RouteResult([], {"reason": reason, "detail": detail if detail is not None else {}}, list(flags or []))


# ---------------------------------------------------------------- pdf
def _route_pdf(data):
    import fitz
    fitz.TOOLS.mupdf_display_errors(False)
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as e:
        return _q("pdf_open_failed", {"error": type(e).__name__})
    try:
        if doc.needs_pass or doc.is_encrypted:
            return _q("encrypted_pdf")
        n = doc.page_count
        if n == 0:
            return _q("zero_pages")
        if n > MAX_PAGES:
            return _q("too_many_pages", {"pages": n, "cap": MAX_PAGES})
        pages = []
        for i in range(n):
            try:
                page = doc.load_page(i)
                r = page.rect
                longest = max(r.width, r.height)
                if longest <= 0:
                    return _q("render_failed", {"page": i, "error": "degenerate_page_box"})
                zoom = min(DPI / 72.0, MAX_SIDE / longest)
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                png = pix.tobytes("png")
            except Exception as e:
                return _q("render_failed", {"page": i, "error": type(e).__name__})
            if not png:
                return _q("empty_render", {"page": i})
            po = PageOut(i, png, pix.width, pix.height)
            del pix, page
            if _sink:
                _sink(po); po = PageOut(i, b"", po.width, po.height)
            pages.append(po)
        return RouteResult(pages)
    finally:
        doc.close()


# ---------------------------------------------------------------- raster images
def _to_8bit(im):
    """16/32-bit integer and float greyscale -> 8-bit L, scaled (not clipped)."""
    import numpy as np
    from PIL import Image
    a = np.asarray(im).astype("float64")
    hi, lo = float(a.max()), float(a.min())
    if im.mode == "F":
        a = (a - lo) / ((hi - lo) or 1.0) * 255
    else:
        full = 65535.0 if hi > 4095 else 4095.0 if hi > 255 else 255.0
        a = a / full * 255
    return Image.fromarray(np.clip(a, 0, 255).astype("uint8"), "L")


def _to_png(im):
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(im)
    if im.mode in ("I", "F") or im.mode.startswith("I;16"):
        im = _to_8bit(im)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        im = bg
    elif im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    if max(im.size) > MAX_SIDE:
        f = MAX_SIDE / max(im.size)
        im = im.resize((max(1, round(im.width * f)), max(1, round(im.height * f))), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue(), im.width, im.height


def _route_image(data, kind):
    from PIL import Image, ImageSequence
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    if kind == "heic":
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            return _q("heic_unsupported")
    flags = []
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            expect = "HEIF" if kind == "heic" else RASTER_FORMATS[kind]
            try:
                im = Image.open(io.BytesIO(data), formats=[expect])
            except Image.UnidentifiedImageError:
                if kind == "heic":
                    raise
                # bytes are another safe raster format than the sniffed kind: flag it, never open exotic formats
                im = Image.open(io.BytesIO(data), formats=list(RASTER_FORMATS.values()))
                flags.append("kind_mismatch")
            actual = (im.format or "").lower()
            if actual == "gif":
                if getattr(im, "n_frames", 1) > 1:
                    flags.append("animated")
                frames = [im]
            elif actual == "tiff":
                n = getattr(im, "n_frames", 1)
                if n > MAX_PAGES:
                    return _q("too_many_pages", {"pages": n, "cap": MAX_PAGES}, flags)
                frames = ImageSequence.Iterator(im)
            else:
                frames = [im]
            pages = []
            for i, fr in enumerate(frames):
                fr.load()
                png, w, h = _to_png(fr)
                po = PageOut(i, png, w, h)
                if _sink:
                    _sink(po); po = PageOut(i, b"", w, h)
                pages.append(po)
            if not pages:
                return _q("zero_pages", None, flags)
            return RouteResult(pages, None, flags)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return _q("image_too_large", None, flags)
    except Exception as e:
        return _q("image_open_failed", {"error": type(e).__name__}, flags)


# ---------------------------------------------------------------- zip / office
def _sniff_member(head):
    if head.startswith(b"%PDF"): return "pdf"
    if head.startswith(b"\xff\xd8\xff"): return "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"): return "png"
    if head[:6] in (b"GIF87a", b"GIF89a"): return "gif"
    if head[:4] in (b"II*\x00", b"MM\x00*"): return "tiff"
    if head[:2] == b"BM": return "bmp"
    if head[:4] == b"PK\x03\x04": return "zip_or_office"
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1": return "ole_office"
    if head[:4] == b"Rar!": return "rar"
    if head[:6] == b"7z\xbc\xaf\x27\x1c": return "7z"
    if head[128:132] == b"DICM": return "dicom"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "heic" if head[8:12] in (b"heic", b"heix", b"mif1", b"msf1") else "mp4_like"
    if not head: return "empty"
    return "unknown"


def _route_zip(data):
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except Exception as e:
        return _q("zip_open_failed", {"error": type(e).__name__})
    with zf:
        names = [i.filename for i in infos]
        nameset = set(names)
        office = None
        if "[Content_Types].xml" in nameset:
            for kind, prefix in (("docx", "word/"), ("xlsx", "xl/"), ("pptx", "ppt/")):
                if any(n.startswith(prefix) for n in names):
                    office = kind
                    break
        if office:
            prefix = {"docx": "word/", "xlsx": "xl/", "pptx": "ppt/"}[office]
            files = [i for i in infos if not i.is_dir()]
            imgs = sum(1 for i in files if i.filename.startswith(prefix + "media/"))
            return _q("office_document", {"office_kind": office, "members": len(files), "embedded_images": imgs})
        total = sum(i.file_size for i in infos)
        ratio = total / max(len(data), 1)
        if total > MAX_UNCOMPRESSED or ratio > MAX_RATIO:
            return _q("zip_bomb", {"uncompressed": total, "compressed": len(data), "ratio": round(ratio, 1)})
        listing, enc = [], 0
        for i in infos[:MAX_LISTING]:
            if i.is_dir():
                continue
            k = "encrypted" if i.flag_bits & 0x1 else "unknown"
            if k == "encrypted":
                enc += 1
            else:
                try:
                    with zf.open(i) as f:  # bounded read of 160 bytes; nothing written to disk
                        k = _sniff_member(f.read(160))
                except Exception:
                    k = "unreadable"
            listing.append({"size": i.file_size, "kind": k})  # member names are never recorded
        return _q("archive", {"members": len([i for i in infos if not i.is_dir()]),
                              "listed": len(listing), "truncated": len(infos) > MAX_LISTING,
                              "encrypted_members": enc, "listing": listing})


# ---------------------------------------------------------------- dicom
def _dicom_detail(data):
    try:
        import pydicom
    except Exception:
        return {}
    try:
        ds = pydicom.dcmread(io.BytesIO(data), stop_before_pixels=True, force=True,
                             specific_tags=["Modality", "Rows", "Columns"])
        out = {}
        for tag in ("Modality", "Rows", "Columns"):
            if tag in ds:
                v = ds[tag].value
                out[tag.lower()] = int(v) if tag != "Modality" else str(v)[:16]
        return out
    except Exception:
        return {}


# ---------------------------------------------------------------- entry point
def route(data: bytes, kind: str, sha256: str) -> RouteResult:
    try:
        if not data:
            return _q("empty")
        if kind == "pdf":
            return _route_pdf(data)
        if kind in IMG_KINDS:
            return _route_image(data, kind)
        if kind == "zip_or_office":
            return _route_zip(data)
        if kind == "dicom":
            return _q("dicom", _dicom_detail(data))
        if kind in PLAIN_QUARANTINE:
            return _q(kind)
        return _q("unknown", {"sniffed_kind": str(kind)[:32]})
    except Exception as e:  # never let one object kill a batch
        return _q("router_error", {"error": type(e).__name__})


# ---------------------------------------------------------------- CLI
def _find_object(objects_dir, sha):
    if not SHA_RE.match(sha):
        return None
    for p in (os.path.join(objects_dir, sha), os.path.join(objects_dir, sha[:2], sha)):
        if os.path.isfile(p):
            return p
    return None


def _row(sha, kind, res):
    return {"sha256": sha, "kind": kind,
            "pages": [{"index": p.index, "width": p.width, "height": p.height} for p in res.pages],
            "quarantine": res.quarantine, "flags": res.flags}


def _drop_pages(out_dir, sha):
    if isinstance(sha, str) and SHA_RE.match(sha):
        for p in glob.glob(os.path.join(out_dir, "pages", f"{sha}_*.png")):
            try:
                os.remove(p)
            except OSError:
                pass


def _work(args):
    global _sink
    sha, kind, objects_dir, out_dir = args
    path = _find_object(objects_dir, sha)
    if path is None:
        return _row(sha, kind, _q("object_missing" if SHA_RE.match(sha) else "bad_sha"))
    with open(path, "rb") as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != sha:
        return _row(sha, kind, _q("sha_mismatch"))
    pdir = os.path.join(out_dir, "pages")

    def sink(p):
        with open(os.path.join(pdir, f"{sha}_{p.index:04d}.png"), "wb") as f:
            f.write(p.png_bytes)
    _sink = sink
    try:
        res = route(data, kind, sha)
    finally:
        _sink = None
    if res.quarantine:  # no half-rendered documents left on disk
        _drop_pages(out_dir, sha)
    return _row(sha, kind, res)


def _child(task, conn):
    try:
        row = _work(task)
    except BaseException as e:
        _drop_pages(task[3], task[0])
        row = _row(task[0], task[1], _q("worker_error", {"error": type(e).__name__}))
    conn.send(row)
    conn.close()


def _run_pool(todo, workers, timeout, emit):
    """One forked process per object: a hang is killed at the deadline, a crash is contained, the rest keep going."""
    ctx = mp.get_context("fork")
    pending, active = list(reversed(todo)), {}
    while pending or active:
        while pending and len(active) < workers:
            task = pending.pop()
            rc, wc = ctx.Pipe(duplex=False)
            p = ctx.Process(target=_child, args=(task, wc)); p.start(); wc.close()
            active[rc] = (p, task, time.monotonic() + timeout)
        ready = mpc.wait(list(active), timeout=0.5)
        now = time.monotonic()
        for rc in list(active):
            p, task, deadline = active[rc]
            if rc in ready:
                try:
                    row = rc.recv()
                except EOFError:
                    row = _row(task[0], task[1], _q("worker_crash")); _drop_pages(task[3], task[0])
            elif now > deadline:
                p.kill()
                row = _row(task[0], task[1], _q("timeout", {"seconds": timeout})); _drop_pages(task[3], task[0])
            else:
                continue
            p.join(5)
            if p.is_alive():
                p.kill(); p.join()
            rc.close(); del active[rc]
            emit(row)


def _repair_tail(path):
    """Drop a torn (unterminated) last line so appended rows start on a fresh line."""
    if not os.path.exists(path):
        return
    with open(path, "rb+") as f:
        data = f.read()
        if data and not data.endswith(b"\n"):
            f.truncate(data.rfind(b"\n") + 1)


def run(manifest, objects_dir, out_dir, workers=6, timeout=None):
    timeout = OBJECT_TIMEOUT if timeout is None else timeout
    os.makedirs(os.path.join(out_dir, "pages"), exist_ok=True)
    rj = os.path.join(out_dir, "route.jsonl")
    _repair_tail(rj)
    done = set()
    if os.path.exists(rj):
        for line in open(rj):
            try:
                done.add(json.loads(line)["sha256"])
            except Exception:
                pass
    todo, bad = [], 0
    for ln, line in enumerate(open(manifest, errors="replace"), 1):
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
            sha, kind = m["sha256"], m.get("kind", "unknown")
            if not isinstance(sha, str) or not isinstance(kind, str):
                raise ValueError("sha256/kind must be strings")
            if sha in done:
                continue
        except Exception as e:  # row content is never echoed (may hold identifiers)
            bad += 1
            print(f"manifest line {ln}: skipped ({type(e).__name__})", file=sys.stderr)
            continue
        done.add(sha)
        todo.append((sha, kind, objects_dir, out_dir))
    n = 0
    with open(rj, "a") as out:
        def emit(row):
            nonlocal n
            out.write(json.dumps(row) + "\n"); out.flush(); n += 1
        _run_pool(todo, workers, timeout, emit)
    if bad:
        print(f"{bad} bad manifest rows skipped", file=sys.stderr)
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("manifest"); ap.add_argument("objects_dir"); ap.add_argument("out_dir")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--timeout", type=float, default=None, help=f"seconds per object (default {OBJECT_TIMEOUT})")
    a = ap.parse_args(argv)
    n = run(a.manifest, a.objects_dir, a.out_dir, a.workers, a.timeout)
    print(f"routed {n} objects -> {a.out_dir}/route.jsonl")


if __name__ == "__main__":
    main()
