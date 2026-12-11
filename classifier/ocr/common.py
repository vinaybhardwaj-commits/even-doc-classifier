"""Shared paths + page loading for the OCR bake-off. PHI data lives under WORK (outside the repo)."""
import os, io, json
from PIL import Image
PAGES = os.path.expanduser("~/rcr/routed/pages")
LABELS = os.path.expanduser("~/rcr/final_labels.jsonl")
KEY = os.path.expanduser("~/rcr/key_opus.jsonl")
WORK = os.path.expanduser("~/rcr/ocr_bakeoff")
MAXSIDE = 1600

def page_jpeg(pid, maxside=MAXSIDE, quality=85):
    im = Image.open(os.path.join(PAGES, pid + ".png")).convert("RGB")
    s = maxside / max(im.size)
    if s < 1: im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
    b = io.BytesIO(); im.save(b, "JPEG", quality=quality); return b.getvalue()

def read_jsonl(p):
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []

def labels():
    return {r["id"]: r["form_code"] for r in read_jsonl(LABELS)}
