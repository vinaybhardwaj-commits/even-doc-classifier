"""Banding + stitching for the R11 handwriting path, and the MedGemma r7 full-page / tiled bake-off arms.
Bands: full-width horizontal strips of a page at native scan resolution, height = width*ratio, overlap fraction `ov` (default 25%); each band is sent as its own image.
Stitch: concatenate band texts top to bottom, dropping a leading line of band k that fuzzy-matches (>=90) one of the last 6 lines already kept (overlap duplicates).
  python medgemma/r11_tile.py <name> <full|tiled> [ratio=0.5] [ov=0.25]   -> ~/rcr/r11/out/<name>.jsonl  (uses the deployed mrd-medgemma reader, key ft/26b-r7)"""
import os, sys, io, json, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PIL import Image
O = os.path.expanduser("~/rcr/r11")
def bands(im, ratio=0.5, ov=0.25):
    W, H = im.size; h = max(64, int(W * ratio)); step = max(32, int(h * (1 - ov)))
    if H <= h: return [(0, H)]
    ys = list(range(0, H - h, step)) + [H - h]
    return [(y, y + h) for y in ys]
def stitch(texts):
    from rapidfuzz import fuzz
    kept = []
    for t in texts:
        lines = [l for l in t.split("\n")]
        skip = 0
        for j, l in enumerate(lines[:8]):
            if l.strip() and any(fuzz.ratio(l.strip().lower(), k.strip().lower()) >= 90 for k in kept[-6:] if k.strip()): skip = j + 1
        kept += lines[skip:]
    return "\n".join(kept)
def jb(im, side=None):
    if side: im = im.copy(); im.thumbnail((side, side))
    b = io.BytesIO(); im.save(b, "JPEG", quality=90); return b.getvalue()
def main(name, mode, ratio=0.5, ov=0.25, key="ft/26b-r7"):
    import modal
    from classifier.ocr.engines import TRANSCRIBE_PROMPT
    S = json.load(open(f"{O}/sample.json")); ids = [r["id"] for r in S["hw"] + S["kn"]]
    rd = modal.Cls.from_name("mrd-medgemma", "ReaderA100")(key=key)
    items, owner = [], []
    for i in ids:
        im = Image.open(f"{O}/img/{i}.png").convert("RGB")
        if mode == "full": parts = [jb(im, 2000)]
        else: parts = [jb(im.crop((0, a, im.width, b))) for a, b in bands(im, ratio, ov)]
        for k, p in enumerate(parts): items.append(dict(id=f"{i}#{k}", system=TRANSCRIBE_PROMPT, user="Process this page.", jpegs=[p])); owner.append(i)
    res, wall = {}, 0.0
    for s in range(0, len(items), 32):
        r = rd.run_batch.remote(items[s:s + 32], max_tokens=3000, repetition_penalty=1.0, loop_guard=True); wall += r["wall_s"]
        for x in r["results"]: res[x["id"]] = x["text"]
        print(name, s + 32, "/", len(items), flush=True)
    with open(f"{O}/out/{name}.jsonl", "w") as f:
        for i in ids:
            ks = sorted((k for k in res if k.startswith(i + "#")), key=lambda k: int(k.split("#")[1]))
            f.write(json.dumps(dict(id=i, text=stitch([res[k] for k in ks]), n_bands=len(ks)), ensure_ascii=False) + "\n")
    open(f"{O}/runs.jsonl", "a").write(json.dumps(dict(name=name, wall_s=wall, n=len(ids), calls=len(items), usd_hr=2.5, ts=time.time())) + "\n"); print("pages/h", round(len(ids) / wall * 3600))
if __name__ == "__main__":
    a = sys.argv; main(a[1], a[2], float(a[3]) if len(a) > 3 else 0.5, float(a[4]) if len(a) > 4 else 0.25)
