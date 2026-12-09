"""Proof-of-concept sample (read-only): 5,000 TC_DOCS + 5,000 OTHER (page 1) and every MULTIPLE document (all pages, max 20)
from Firestore all_documents; files read from the even-prod buckets and rendered to JPEG (long side <= 1400 px)."""
import csv, json, re, os, random, collections, sys
from concurrent.futures import ThreadPoolExecutor
import fitz
from google.cloud import storage
csv.field_size_limit(10**8)
H = os.path.expanduser("~/mrd/poc"); os.makedirs(f"{H}/img", exist_ok=True)
HOST = {"appdata.even.in": "even-prod-app-data", "emrdata.even.in": "even-prod-emr-data"}
def loc(uri):
    m = re.match(r"https?://storage\.googleapis\.com/([^/]+)/(.+)$", uri) or re.match(r"https?://([^/]+)/(.+)$", uri)
    if not m: return None
    b = HOST.get(m.group(1), m.group(1)) if "storage.googleapis.com" not in uri else m.group(1)
    return (b, m.group(2).replace("%20", " ")) if b.startswith("even-prod") else None
pool = collections.defaultdict(list)
for r in csv.DictReader(open(os.path.expanduser("~/Downloads/Metabase/doccls_poc_pool_1209.csv"))):
    t = re.findall(r'"type"\W+([A-Z_]+)', r["ct"])
    l = loc(r["uri"])
    if len(t) == 1 and l: pool[t[0]].append({"uid": r["uid"], "source": r["source"], "type": t[0], "bucket": l[0], "path": l[1]})
rnd = random.Random(12); pick = []
for t, n in (("TC_DOCS", 5000), ("OTHER", 5000), ("MULTIPLE", 10**6)):
    rs = pool[t]; rnd.shuffle(rs); pick += rs[:n]
print({t: len(v) for t, v in pool.items()}, "picked", len(pick), flush=True)
json.dump(pick, open(f"{H}/sample.json", "w"))
cl = storage.Client(project="clinical-infra")
def jpg(pix):
    if pix.alpha or pix.n > 3: pix = fitz.Pixmap(fitz.csRGB, pix)
    if max(pix.width, pix.height) > 1400:
        f = 1400 / max(pix.width, pix.height); pix = fitz.Pixmap(pix, int(pix.width * f), int(pix.height * f), None)
    return pix.tobytes("jpg", jpg_quality=80)
def one(r):
    allp = r["type"] == "MULTIPLE"
    first = f"{H}/img/{r['uid']}.jpg" if not allp else f"{H}/img/{r['uid']}__p1.jpg"
    if os.path.exists(first): return "have"
    try:
        data = cl.bucket(r["bucket"]).blob(r["path"]).download_as_bytes(checksum=None)
        ext = r["path"].lower().rsplit(".", 1)[-1]
        if data[:4] == b"%PDF" or ext == "pdf":
            d = fitz.open(stream=data, filetype="pdf")
            pages = range(min(len(d), 20)) if allp else [0]
            for p in pages:
                fn = f"{H}/img/{r['uid']}__p{p+1}.jpg" if allp else first
                open(fn, "wb").write(jpg(d[p].get_pixmap(dpi=110)))
        else:
            pix = fitz.Pixmap(data) if ext in ("png", "jpg", "jpeg") else fitz.open(stream=data, filetype=ext)[0].get_pixmap(dpi=110)
            open(first, "wb").write(jpg(pix))
        return "ok"
    except Exception as e:
        return "fail:" + type(e).__name__
n = 0; c = collections.Counter()
with ThreadPoolExecutor(16) as ex:
    for res in ex.map(one, pick):
        c[res.split(":")[0] if not res.startswith("fail") else res] += 1; n += 1
        if n % 500 == 0: print(n, dict(c), flush=True)
print("DONE", dict(c), flush=True)
