"""Sample uploaded patient documents from Firestore (all_documents via db13 exports) per MedicalDocumentType,
download them read-only from the even-prod buckets and render page 1 to PNG for the classifier readers."""
import csv, json, re, os, random, collections, io, sys
from concurrent.futures import ThreadPoolExecutor
from google.cloud import storage
csv.field_size_limit(10**8)
H = os.path.expanduser("~/mrd/uploads"); os.makedirs(f"{H}/png", exist_ok=True)
HOST = {"appdata.even.in": "even-prod-app-data", "emrdata.even.in": "even-prod-emr-data"}
def loc(uri):
    m = re.match(r"https?://storage\.googleapis\.com/([^/]+)/(.+)$", uri) or re.match(r"gs://([^/]+)/(.+)$", uri)
    if m: return m.group(1), m.group(2)
    m = re.match(r"https?://([^/]+)/(.+)$", uri)
    if m and m.group(1) in HOST: return HOST[m.group(1)], m.group(2)
    return None
rows = {}
for f in ("mrd_upload_pool_sample3.csv", "mrd_upload_pool_rare.csv"):
    for r in csv.DictReader(open(os.path.expanduser(f"~/Downloads/Metabase/{f}"))):
        types = re.findall(r'"type"\W+([A-Z_]+)', r["ct"])
        if len(types) != 1 or "drive_ingestion" in r["uri"]: continue
        l = loc(r["uri"].replace(" ", "%20"))
        if l: rows[r["uid"]] = {"uid": r["uid"], "source": r["source"], "type": types[0], "bucket": l[0], "path": l[1].replace("%20", " ")}
by = collections.defaultdict(list)
for r in rows.values(): by[r["type"]].append(r)
rnd = random.Random(9); pick = []
for t, rs in by.items():
    rnd.shuffle(rs); pick += rs[:150 if t == "TC_DOCS" else 60]
print("pool", len(rows), "types", len(by), "sample", len(pick)); print(sorted(((t, min(len(v), 150 if t=='TC_DOCS' else 60)) for t, v in by.items()), key=lambda x: -x[1]))
json.dump(pick, open(f"{H}/sample.json", "w"))
import fitz
cl = storage.Client(project="clinical-infra")
def one(r):
    out = f"{H}/png/{r['uid']}.png"
    if os.path.exists(out): return "have"
    try:
        data = cl.bucket(r["bucket"]).blob(r["path"]).download_as_bytes(checksum=None)
        ext = r["path"].lower().rsplit(".", 1)[-1]
        if data[:4] == b"%PDF" or ext == "pdf":
            d = fitz.open(stream=data, filetype="pdf"); pix = d[0].get_pixmap(dpi=110)
        else:
            pix = fitz.Pixmap(data) if ext in ("png", "jpg", "jpeg") else fitz.open(stream=data, filetype=ext)[0].get_pixmap(dpi=110)
            if pix.alpha: pix = fitz.Pixmap(pix, 0)
        if max(pix.width, pix.height) > 1400:
            f = 1400 / max(pix.width, pix.height); pix = fitz.Pixmap(pix, int(pix.width * f), int(pix.height * f), None)
        open(out, "wb").write(pix.tobytes("png")); return "ok"
    except Exception as e:
        return "fail:" + type(e).__name__ + ":" + str(e)[:60]
with ThreadPoolExecutor(12) as ex: res = list(ex.map(one, pick))
print(collections.Counter(x.split(":")[0] for x in res)); print(collections.Counter(x[:80] for x in res if x.startswith("fail")).most_common(5))
