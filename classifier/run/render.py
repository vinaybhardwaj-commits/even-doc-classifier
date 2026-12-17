"""The one page render both MedGemma stages (C10 classify, reader) send to Modal. Production pages are PNG from the route stage (150 dpi, long side <= 2000); the adapters were trained on
JPEG renders at 120 dpi, long side <= 1600, quality 85 (medgemma/mrd_render.py, build_train.py, classifier.ocr.common.page_jpeg). So: long side capped at 1600 (LANCZOS), JPEG q85."""
import io

TRAIN_MAX_SIDE, TRAIN_JPEG_Q = 1600, 85


def page_jpeg(path, max_side=TRAIN_MAX_SIDE, quality=TRAIN_JPEG_Q):
    from PIL import Image
    im = Image.open(path)
    if path.lower().endswith((".jpg", ".jpeg")) and im.format == "JPEG" and max(im.size) <= max_side: return open(path, "rb").read()      # already a training-size JPEG render
    im = im.convert("RGB"); s = max_side / max(im.size)
    if s < 1: im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    b = io.BytesIO(); im.save(b, "JPEG", quality=quality); return b.getvalue()
