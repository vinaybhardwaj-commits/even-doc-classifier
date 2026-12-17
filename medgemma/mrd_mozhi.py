"""Fetch the Kannada split of darknight054/indic-mozhi-ocr into volume mrd-kannada-data (/k/mozhi). Source + 'licence unstated; used on owner's instruction 11 Dec 2026'."""
import modal
app = modal.App("mrd-mozhi")
vol = modal.Volume.from_name("mrd-kannada-data", create_if_missing=True)
hf = modal.Secret.from_name("ddi-hf")   # reused read-only
img = modal.Image.debian_slim(python_version="3.11").pip_install("huggingface_hub[hf_transfer]").env({"HF_HUB_ENABLE_HF_TRANSFER": "1"})
REPO = "darknight054/indic-mozhi-ocr"

@app.function(image=img, secrets=[hf], volumes={"/k": vol}, timeout=3000)
def listing():
    import os
    from huggingface_hub import HfApi
    t = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    fs = HfApi(token=t).list_repo_files(REPO, repo_type="dataset")
    return fs[:400], len(fs)

@app.function(image=img, secrets=[hf], volumes={"/k": vol}, timeout=3000)
def fetch(pattern: str = "*annada*"):
    import os
    from huggingface_hub import snapshot_download
    t = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    p = snapshot_download(REPO, repo_type="dataset", allow_patterns=[pattern, "README*", "*.md"], local_dir="/k/mozhi", token=t)
    vol.commit()
    n = sum(len(f) for _, _, f in os.walk(p)); return p, n

@app.local_entrypoint()
def main(pattern: str = "", list_only: bool = False):
    if list_only or not pattern:
        fs, n = listing.remote(); print(n, "files"); print("\n".join(fs[:60]))
    else: print(fetch.remote(pattern))

@app.function(image=img.pip_install("pyarrow", "pillow"), volumes={"/k": vol}, timeout=600)
def peek():
    import pyarrow.parquet as pq, io, glob
    from PIL import Image
    out = {}
    for f in sorted(glob.glob("/k/mozhi/kannada/*.parquet")):
        pf = pq.ParquetFile(f); out[f.split("/")[-1]] = (pf.metadata.num_rows, pf.schema_arrow.names)
    t = pq.ParquetFile("/k/mozhi/kannada/train-00000-of-00001.parquet").read_row_group(0).slice(0, 5).to_pylist()
    rows = []
    for r in t:
        im = [v for v in r.values() if isinstance(v, dict) and "bytes" in v][0]; i = Image.open(io.BytesIO(im["bytes"]))
        rows.append(({k: v for k, v in r.items() if not (isinstance(v, dict) and "bytes" in v)}, i.size))
    return out, rows

@app.local_entrypoint()
def look():
    print(peek.remote())

# ---- compose Mozhi word crops into form-like pages (+ raw crops) -> /data/v4moz on mrd-medgemma-data
data_vol = modal.Volume.from_name("mrd-medgemma-data")
comp_img = img.pip_install("pyarrow", "pillow", "numpy")

@app.function(image=comp_img, volumes={"/k": vol, "/data": data_vol}, cpu=2, memory=6144, timeout=3000, max_containers=24)
def compose(start: int, n: int, seed: int, n_crops: int, out: str = "v4moz"):
    import pyarrow.parquet as pq, io, json, random, os
    from PIL import Image, ImageFilter, ImageChops, ImageDraw
    rnd = random.Random(seed)
    prompt = open([p for p in __import__("glob").glob("/data/assets/**/prompt.txt", recursive=True)][0]).read()
    t = pq.read_table("/k/mozhi/kannada/train-00000-of-00001.parquet", columns=["image", "text"]).to_pylist()
    o = f"/data/{out}"; os.makedirs(o + "/imgs", exist_ok=True)
    def word(): r = rnd.choice(t); return Image.open(io.BytesIO(r["image"]["bytes"])).convert("L"), r["text"]
    recs = []
    for k in range(start, start + n):
        W = rnd.choice([1000, 1100, 1200]); H = int(W * rnd.choice([1.35, 1.41, 1.45])); bg = rnd.randint(228, 255)
        pg = Image.new("L", (W, H), bg); sc = rnd.uniform(0.6, 0.95); m = rnd.randint(50, 90); y = rnd.randint(40, 90); lab = []
        lim = rnd.randint(8, 22); ink = rnd.randint(0, 70)
        for _ in range(lim):
            lh = int(48 * sc)
            if y + lh > H - 80: break
            x = m + rnd.choice([0, 0, 0, 40]); words = []
            while True:
                w, tx = word(); w = w.resize((max(1, int(w.width * sc)), lh), Image.LANCZOS)
                if x + w.width > W - m: break
                w = w.point(lambda v: min(255, v + ink)) if ink else w
                pg.paste(ImageChops.multiply(pg.crop((x, y, x + w.width, y + lh)), w), (x, y)); words.append(tx); x += w.width + rnd.randint(int(12 * sc), int(26 * sc))
                if len(words) >= rnd.choice([4, 6, 8, 12]): break
            if words: lab.append(" ".join(words))
            y += int(lh * rnd.uniform(1.4, 1.9)) + (rnd.randint(0, 20) if rnd.random() < .12 else 0)
        im = pg.convert("RGB")
        if rnd.random() < .8: im = im.rotate(rnd.uniform(-2, 2), fillcolor=(bg, bg, bg), resample=Image.BICUBIC)
        if rnd.random() < .5: im = im.filter(ImageFilter.GaussianBlur(rnd.uniform(.3, 1.0)))
        nm = f"moz{k:06d}"; im.save(f"{o}/imgs/{nm}.jpg", quality=rnd.randint(55, 85))
        recs.append(dict(id=nm, task="read", image=nm + ".jpg", system=prompt, user="Process this page.", target="\n".join(lab), stratum="kannada_moz", cls="OTHER", file="moz"))
    for j in range(n_crops):
        w, tx = word(); nm = f"mozc{start}_{j}"
        if rnd.random() < .5: w = w.filter(ImageFilter.GaussianBlur(rnd.uniform(.3, .8)))
        w.convert("RGB").save(f"{o}/imgs/{nm}.jpg", quality=80)
        recs.append(dict(id=nm, task="read", image=nm + ".jpg", system=prompt, user="Process this page.", target=tx, stratum="kannada_moz_crop", cls="OTHER", file="moz"))
    with open(f"{o}/moz_{start}.jsonl", "w") as f:
        for r in recs: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    data_vol.commit(); return len(recs)

@app.local_entrypoint()
def run_compose(pages: int = 6000, crops: int = 4000, chunk: int = 250):
    cs = crops * chunk // pages
    args = [(s, min(chunk, pages - s), 500 + s // chunk, cs) for s in range(0, pages, chunk)]
    print(sum(compose.starmap(args)), "records")
