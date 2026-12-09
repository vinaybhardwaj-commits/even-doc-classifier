"""Render tier-2 pages to PNG (110 dpi) from the mirror bucket into ~/mrd/dataset/v3/png/<id>.png. Resumable."""
import json, os, collections, fitz
from concurrent.futures import ThreadPoolExecutor
from google.cloud import storage
H = os.path.expanduser("~/mrd"); out = f"{H}/dataset/v3/png"; os.makedirs(out, exist_ok=True)
obj = {json.loads(l)["sha256"]: json.loads(l)["object"] for l in open(f"{H}/dataset/labels.jsonl")}
want = collections.defaultdict(list)
for l in open(f"{H}/dataset/v3/tier2.jsonl"):
    r = json.loads(l)
    if not os.path.exists(f"{out}/{r['id']}.png"): want[r["sha256"]].append(r["page"])
b = storage.Client(project="clinical-infra").bucket("clinical-infra-mrd-drive-mirror")
def one(sha):
    d = fitz.open(stream=b.blob(obj[sha]).download_as_bytes(), filetype="pdf")
    for p in want[sha]:
        open(f"{out}/{sha[:16]}_p{p}.png", "wb").write(d[p - 1].get_pixmap(dpi=110).tobytes("png"))
    return len(want[sha])
n = 0
with ThreadPoolExecutor(8) as ex:
    for k in ex.map(one, list(want)): n += k
print("rendered", n, "pages from", len(want), "docs")
