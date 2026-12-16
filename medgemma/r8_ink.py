"""CPU-only Modal job: ink fraction for every real r6 page image; writes /data/r8/ink.jsonl and 1400px copies of low-ink pages to /data/r8/lowink/ (for the blank vote). No GPU, no training rows.
deploy: modal deploy medgemma/r8_ink.py ; start: python -c "import modal;modal.Function.from_name('mrd-r8-ink','run').spawn()" """
import modal, os, json
app = modal.App("mrd-r8-ink")
data = modal.Volume.from_name("mrd-medgemma-data")
img = modal.Image.debian_slim(python_version="3.11").pip_install("pillow")
LOW = 0.03
def one(i):
    from PIL import Image
    try:
        im = Image.open(f"/data/r6/imgs/{i}.jpg"); g = im.convert("L"); h = g.histogram(); n = sum(h); ink = sum(h[:128]) / n if n else 0.0
        if ink <= LOW:
            im = im.convert("RGB"); f = 1400 / max(im.size)
            if f < 1: im = im.resize((int(im.width * f), int(im.height * f)))
            im.save(f"/data/r8/lowink/{i}.jpg", quality=80)
        return {"id": i, "ink": round(ink, 5)}
    except Exception as e: return {"id": i, "error": str(e)[:80]}
@app.function(image=img, volumes={"/data": data}, timeout=7200, cpu=8, memory=8192)
def run():
    from multiprocessing import Pool
    os.makedirs("/data/r8/lowink", exist_ok=True)
    ids = sorted(f[:-4] for f in os.listdir("/data/r6/imgs") if len(f) > 60 and f.endswith(".jpg"))
    with Pool(8) as p: rows = p.map(one, ids, chunksize=64)
    with open("/data/r8/ink.jsonl", "w") as f:
        for r in rows: f.write(json.dumps(r) + "\n")
    data.commit(); return len(ids)

def _mask(i):
    from PIL import Image, ImageDraw
    try:
        im = Image.open(f"/data/r6/imgs/{i}.jpg").convert("RGB"); W, H = im.size
        ImageDraw.Draw(im).rectangle([0, 0, W, int(0.18 * H)], fill=(255, 255, 255)); im.save(f"/data/r8/masked/{i}.jpg", quality=90); return i
    except Exception: return None
@app.function(image=img, volumes={"/data": data}, timeout=3600, cpu=8, memory=8192)
def mask(ids: list):
    """title-masked copies (top 18% blanked, same as verify.mask_title_band) of the given title_rule page ids -> /data/r8/masked/<id>.jpg"""
    from multiprocessing import Pool
    os.makedirs("/data/r8/masked", exist_ok=True)
    with Pool(8) as p: done = [x for x in p.map(_mask, ids, chunksize=32) if x]
    data.commit(); return done
