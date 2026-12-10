"""Blank-page detection for scanned EHRC pages that carry a printed title.

A page is "blank" when the form is printed but nothing was filled in, or when its content is struck
through / cancelled. Two stages:
  1. pixel_test: cheap ink-coverage test outside the header band and printed grid lines.
     Returns "blank" (clearly blank), "filled" (clearly filled) or "unsure".
  2. model_check: only for "unsure" pages. Claude Sonnet 5.5 on Bedrock returns
     {"blank": bool, "struck_through": bool}. Fixed instructions sit in `system` followed by a cachePoint;
     nothing page-specific goes in `system`.
cv2, fitz (PyMuPDF) and boto3 are imported lazily so the module imports without them.
"""
import json, re

MODEL_ID = "global.anthropic.claude-sonnet-5-5"
REGION = "ap-south-1"
PROFILE = "bedrock"
SESSION_NAME = "page-blank-check"

BLANK_MAX = 0.35    # ink % below this: clearly blank (near-empty page)
FILLED_MIN = 4.0    # ink % above this: clearly filled
DPI = 72

SYSTEM_TEXT = """You check single scanned pages from a hospital's paper medical records. Each page is an image. Decide whether the page is BLANK and whether it is STRUCK THROUGH.

Definitions
- blank: the page carries no patient-specific content. This covers (a) an unfilled form: the printed title, headings, grid, boxes and instructions are there but nothing was written, stamped, ticked or typed in the fields; (b) a page whose only marks are a hospital logo, page number, header band, a patient-label sticker with nothing else, or faint bleed-through of writing from the other side of the sheet; (c) a plain, crumpled or near-empty sheet.
- struck_through: a pen line, usually a long diagonal or a cross (X), has been drawn across the form to cancel it, or the unused lower part of a chart has been struck out. Set struck_through true whenever such a cancelling stroke is visible, even if the page also has some entries.
- A page with even one genuine entry (a date, a dose, a value, a signature, a name written into a field, a ticked box, a sticker with clinical content, a handwritten note) is NOT blank, even if the rest of the form is empty or struck through. A chart with one entry and the rest struck out is not blank: blank false, struck_through true.
- A page that is struck through and has no genuine entries is blank true and struck_through true.
- Printed text that belongs to the form (title, column headings, instructions, consent wording, terms and conditions, legal text, hospital name, form number, version) does not count as an entry. A printed information leaflet, a consent text page or a terms page is not blank just because nobody wrote on it, unless it is a form with fields that were meant to be filled in and are empty. If the page is a purely informational printed sheet with no fields (for example a patient-rights leaflet), set blank false.
- Faint grey or mirrored text from the reverse side of the sheet is bleed-through and is not an entry.
- Rubber stamps, hospital stamps and signature blocks with nothing else on the page: if the page is only a stamp or only a signature line with no clinical content, treat it as blank true.
- Scans may be rotated or upside down, skewed, low contrast or photographed. Judge content, not orientation.

Examples
- IV infusion therapy chart, all rows empty, a diagonal line across the sheet: {"blank": true, "struck_through": true}
- Equipment usage log with two dated rows filled and the rest struck through: {"blank": false, "struck_through": true}
- Completely white or crumpled sheet with no form: {"blank": true, "struck_through": false}
- Handwritten GRBS chart with values and initials: {"blank": false, "struck_through": false}
- Checklist with title and ticks in several boxes: {"blank": false, "struck_through": false}
- Empty bordered page with only a logo and faint bleed-through: {"blank": true, "struck_through": false}

Output
Reply with a single JSON object and nothing else, exactly in this form:
{"blank": true|false, "struck_through": true|false}
Do not add explanations, markdown fences or extra keys. Never copy or describe patient names, numbers or other identifying details from the page."""


# ---------------------------------------------------------------- stage 1: pixels
def ink_percent(gray):
    """Percentage of 'ink' pixels in the body of the page, ignoring printed grid lines.

    gray: 2-D uint8 array (white = 255). Header band (top 12%), footer (bottom 5%) and side margins are
    excluded; long horizontal/vertical runs (printed table rules, borders) are subtracted; isolated
    specks are removed by a 2x2 opening.
    """
    import cv2
    import numpy as np
    h, w = gray.shape
    th = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 12)
    hl = cv2.morphologyEx(th, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, w // 12), 1)))
    vl = cv2.morphologyEx(th, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, h // 12))))
    lines = cv2.dilate(hl | vl, np.ones((3, 3), np.uint8))
    rest = (th & ~lines)[int(.12 * h):int(.95 * h), int(.03 * w):int(.97 * w)]
    rest = cv2.morphologyEx(rest, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return float(rest.mean()) / 2.55 if rest.size else 0.0


def pixel_test(gray, blank_max=BLANK_MAX, filled_min=FILLED_MIN):
    """Return (verdict, ink_percent); verdict in {"blank", "filled", "unsure"}."""
    ink = ink_percent(gray)
    if ink < blank_max:
        return "blank", ink
    if ink > filled_min:
        return "filled", ink
    return "unsure", ink


# ---------------------------------------------------------------- rendering
def render_gray(pdf_bytes, page=1, dpi=DPI):
    """Render 1-based `page` of a PDF to a gray uint8 array."""
    import fitz
    import numpy as np
    d = fitz.open(stream=pdf_bytes, filetype="pdf")
    pm = d[page - 1].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
    return np.frombuffer(pm.samples, np.uint8).reshape(pm.h, pm.w)


def render_jpeg(pdf_bytes, page=1, dpi=100):
    import fitz
    d = fitz.open(stream=pdf_bytes, filetype="pdf")
    return d[page - 1].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY).tobytes("jpeg")


# ---------------------------------------------------------------- stage 2: model
def make_client():
    import boto3
    return boto3.Session(profile_name=PROFILE, region_name=REGION).client("bedrock-runtime")


def parse_answer(text):
    """Parse the model's JSON reply into (blank, struck_through); raise ValueError if unusable."""
    m = re.search(r"\{.*?\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in model reply")
    o = json.loads(m.group(0))
    return bool(o["blank"]), bool(o.get("struck_through", False))


def model_check(jpeg, client=None):
    """Ask the model about one page image (JPEG bytes). Returns dict with blank, struck_through, usage."""
    client = client or make_client()
    resp = client.converse(
        modelId=MODEL_ID,
        system=[{"text": SYSTEM_TEXT}, {"cachePoint": {"type": "default"}}],
        messages=[{"role": "user", "content": [
            {"image": {"format": "jpeg", "source": {"bytes": jpeg}}},
            {"text": "Check this page."}]}],
        inferenceConfig={"maxTokens": 40, "temperature": 0},
    )
    text = "".join(c.get("text", "") for c in resp["output"]["message"]["content"])
    blank, struck = parse_answer(text)
    return {"blank": blank, "struck_through": struck, "usage": resp.get("usage", {})}


# ---------------------------------------------------------------- combined
def classify_page(pdf_bytes, page=1, client=None, use_model=True):
    """Classify one PDF page. Returns dict: blank (bool|None), struck_through, source, ink.

    A page counts as blank for downstream use when `blank` is true (a struck-through page with no entries
    is blank; a struck-through page with entries is not). blank is None when the page is unsure and the
    model is disabled or failed.
    """
    verdict, ink = pixel_test(render_gray(pdf_bytes, page))
    out = {"ink": round(ink, 3), "pixel": verdict}
    if verdict != "unsure":
        out.update(blank=(verdict == "blank"), struck_through=None, source="pixel")
        return out
    if not use_model:
        out.update(blank=None, struck_through=None, source="unsure")
        return out
    try:
        r = model_check(render_jpeg(pdf_bytes, page), client)
    except Exception as e:  # keep the batch going; caller can retry rows with source == "error"
        out.update(blank=None, struck_through=None, source="error", error=type(e).__name__)
        return out
    out.update(blank=r["blank"], struck_through=r["struck_through"], source="model", usage=r["usage"])
    return out
