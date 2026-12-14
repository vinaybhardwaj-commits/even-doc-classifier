"""Render every page of a PDF or image to JPEG: 150 dpi, q80, long side <= 1400 px."""
import pymupdf as fitz

EXT_FT = {"pdf": "pdf", "jpg": "jpeg", "png": "png", "tif": "tiff"}


def render_pages(data, ext, dpi=150, max_side=1400, quality=80):
    doc = fitz.open(stream=data, filetype=EXT_FT.get(ext, ext))
    out = []
    for page in doc:
        r = page.rect
        scale = min(dpi / 72.0, max_side / max(r.width, r.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        out.append(pix.tobytes("jpeg", jpg_quality=quality))
    return out
