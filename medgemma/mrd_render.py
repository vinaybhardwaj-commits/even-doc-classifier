"""Render page images from the GCS PDF mirror on Modal CPU (PHI to Modal approved by Dr Bhardwaj). Writes /data/<out>/imgs/<page_id>.jpg (fitz dpi 120, max side 1600, JPEG q85).
Credentials: Modal secret mrd-gcs (service-account JSON in GCS_KEY_JSON). obj_index (sha -> blob) is read from /data/r5/obj_index.json.
modal run medgemma/mrd_render.py --list ~/rcr/medgemma/r5/render_list.txt --out r5"""
import modal, os, json
app = modal.App("mrd-render")
vol = modal.Volume.from_name("mrd-medgemma-data")
img = modal.Image.debian_slim(python_version="3.11").pip_install("pymupdf", "google-cloud-storage", "pillow")

@app.function(image=img, volumes={"/data": vol}, secrets=[modal.Secret.from_name("mrd-gcs")], cpu=2, memory=4096, timeout=3000, max_containers=48)
def render(ids: list, out: str):
    import fitz, io, collections
    from google.oauth2 import service_account
    from google.cloud import storage
    fitz.TOOLS.mupdf_display_errors(False)
    cred = service_account.Credentials.from_service_account_info(json.loads(os.environ["GCS_KEY_JSON"]))
    b = storage.Client(project="clinical-infra", credentials=cred).bucket("clinical-infra-mrd-drive-mirror")
    idx = json.load(open("/data/r5/obj_index.json")); o = f"/data/{out}/imgs"; os.makedirs(o, exist_ok=True)
    by = collections.defaultdict(list)
    for i in ids: by[i.rsplit("_", 1)[0]].append(i)
    ok, bad = 0, []
    from PIL import Image
    for sha, pages in by.items():
        try:
            data = b.blob(idx[sha]).download_as_bytes(); doc = None
            try: doc = fitz.open(stream=data, filetype="pdf")
            except Exception: pass
            for i in pages:
                dst = f"{o}/{i}.jpg"
                if os.path.exists(dst): ok += 1; continue
                pg = int(i.rsplit("_", 1)[1])
                try:
                    pm = doc[pg].get_pixmap(dpi=120) if doc else fitz.Pixmap(data)
                    if max(pm.width, pm.height) > 1600: k = 1600 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * k), int(pm.height * k), None)
                    if pm.alpha or pm.n > 3: pm = fitz.Pixmap(fitz.csRGB, pm)
                    Image.open(io.BytesIO(pm.tobytes("png"))).convert("RGB").save(dst, "JPEG", quality=85); ok += 1
                except Exception as e: bad.append((i, repr(e)[:60]))
        except Exception as e: bad += [(i, repr(e)[:60]) for i in pages]
    vol.commit(); return ok, bad[:5], len(bad)

@app.local_entrypoint()
def main(list: str, out: str = "r5", limit: int = 0, chunk: int = 60):
    ids = [l.strip() for l in open(os.path.expanduser(list)) if l.strip()]
    if limit: ids = ids[:limit]
    by = {}
    for i in ids: by.setdefault(i.rsplit("_", 1)[0], []).append(i)
    groups, cur = [], []
    for s, ps in by.items():
        cur += ps
        if len(cur) >= chunk: groups.append(cur); cur = []
    if cur: groups.append(cur)
    tot_ok = tot_bad = 0
    for ok, bad, nb in render.starmap([(g, out) for g in groups], order_outputs=False):
        tot_ok += ok; tot_bad += nb
        if bad: print("bad sample", bad[:2])
    print("rendered", tot_ok, "bad", tot_bad, "of", len(ids))
