"""Reader A: check that every image a readerA row points at exists on the volume (rows reference ../../r11, ../../r12 and older rounds' image dirs).
  modal run medgemma/mrd_readera.py::verify"""
import modal, os, json
app = modal.App("mrd-readera"); vol = modal.Volume.from_name("mrd-medgemma-data")
img = modal.Image.debian_slim(python_version="3.11")
@app.function(image=img, volumes={"/data": vol}, cpu=2, timeout=1800)
def check(setname: str = "readerA"):
    o = f"/data/{setname}"; miss = []; n = 0
    for f in ("train", "val"):
        for l in open(f"{o}/{f}.jsonl"):
            r = json.loads(l); n += 1
            if not os.path.exists(os.path.normpath(f"{o}/imgs/{r['image']}")): miss.append(r["image"])
    return dict(rows=n, missing=len(miss), examples=miss[:3])
@app.local_entrypoint()
def verify(setname: str = "readerA"): print(check.remote(setname))
