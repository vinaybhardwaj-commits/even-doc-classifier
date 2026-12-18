"""The one page render both MedGemma stages (C10 classify, reader) send to Modal. Production pages are PNG from the route stage (150 dpi, long side <= 2000); the adapters were trained on
JPEG renders at 120 dpi, long side <= 1600, quality 85 (medgemma/mrd_render.py, build_train.py, classifier.ocr.common.page_jpeg). So: long side capped at 1600 (LANCZOS), JPEG q85."""
import io

TRAIN_MAX_SIDE, TRAIN_JPEG_Q = 1600, 85


C10_SCALE = 120 / 150      # C10 was trained on 120 dpi renders (medgemma/mrd_render.py); production route pages are 150 dpi (classifier.ingest.format_router.DPI)


def page_jpeg(path, max_side=TRAIN_MAX_SIDE, quality=TRAIN_JPEG_Q, scale=1.0):
    """scale < 1 first resamples the page (C10: 120/150 dpi), then the long side is capped at max_side."""
    from PIL import Image
    im = Image.open(path)
    if scale == 1.0 and path.lower().endswith((".jpg", ".jpeg")) and im.format == "JPEG" and max(im.size) <= max_side: return open(path, "rb").read()      # already a training-size JPEG render
    im = im.convert("RGB")
    if scale < 1.0: im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    s = max_side / max(im.size)
    if s < 1: im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    b = io.BytesIO(); im.save(b, "JPEG", quality=quality); return b.getvalue()
