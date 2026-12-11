"""Student classifier data prep. Usage: prep.py render [N_PROC] | prep.py manifest
render: for every labelled page, write thumbs/<sha>_<page0>.jpg (grayscale, 512px long side, q80) and hdr/<..>.jpg
(top 18% of the page, 1024px wide). Shwetha pages are rendered from the mirror bucket PDFs, RCR pages from routed PNGs. Resumable.
manifest: build manifest.jsonl (sha, page, form_code, l1, family, decided_by, blank, src, split) and counts. Data stays out of git."""
import io, json, os, sys, collections, csv
from multiprocessing import Pool
from common import *

TH, HD = f"{DATA}/thumbs", f"{DATA}/hdr"
def load_pages():
    """-> list of dict(sha, page0, form_code, decided_by, blank, src, obj)"""
    man = {}
    for j in read_jsonl(f"{HOME}/rcr/xl/manifest_shwetha.jsonl"):
        if "sha256" in j: man[j["sha256"]] = j["object"]
    rows = []
    for j in read_jsonl(LAB_X):
        rows.append(dict(sha=j["sha256"], page0=j["page"] - 1, form_code=j["form_code"], decided_by=j["source"],
                         blank=j.get("blank"), src="X", obj=man.get(j["sha256"]), l1=j.get("pulse_class"), family=j.get("family")))
    for j in read_jsonl(LAB_R):
        sha, p = j["id"].rsplit("_", 1)
        rows.append(dict(sha=sha, page0=int(p), form_code=j["form_code"], decided_by=j["decided_by"], blank=None, src="R", obj=None, l1=None, family=None))
    return rows

def shrink(im):
    from PIL import Image
    im = im.convert("L"); w, h = im.size
    full = im.resize((1024, max(1, round(h * 1024 / w))), Image.LANCZOS) if w != 1024 else im
    hdr = full.crop((0, 0, 1024, max(1, round(full.height * 0.18))))
    s = 512 / max(w, h); th = im.resize((max(1, round(w * s)), max(1, round(h * s))), Image.LANCZOS)
    return th, hdr

def work(args):
    sha, pages, obj = args   # pages: list of page0
    import fitz
    from PIL import Image
    todo = [p for p in pages if not (os.path.exists(f"{TH}/{page_key(sha,p)}.jpg") and os.path.exists(f"{HD}/{page_key(sha,p)}.jpg"))]
    if not todo: return (sha, 0, 0)
    ok = 0; doc = None
    def save(p, im):
        th, hd = shrink(im); k = page_key(sha, p)
        th.save(f"{TH}/{k}.jpg", quality=80); hd.save(f"{HD}/{k}.jpg", quality=80)
    if obj is None:  # RCR pngs
        for p in todo:
            f = f"{HOME}/rcr/routed/pages/{page_key(sha,p)}.png"
            if os.path.exists(f): save(p, Image.open(f)); ok += 1
        return (sha, ok, len(todo) - ok)
    from google.cloud import storage
    cli = storage.Client.from_service_account_json(f"{HOME}/.mrd-sweep/mrd-classifier-key.json", project="clinical-infra")
    local = f"{HOME}/rcr/{obj}"
    try: data = open(local, "rb").read() if os.path.exists(local) else cli.bucket("clinical-infra-mrd-drive-mirror").blob(obj).download_as_bytes()
    except Exception: return (sha, 0, len(todo))
    try:
        doc = fitz.open(stream=data, filetype=obj.rsplit(".", 1)[-1]) if not obj.endswith(".pdf") else fitz.open(stream=data, filetype="pdf")
    except Exception: doc = None
    for p in todo:
        try:
            if doc is not None and p < doc.page_count:
                pg = doc[p]; z = 1024 / pg.rect.width if pg.rect.width else 1
                pm = pg.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csGRAY, alpha=False)
                save(p, Image.frombytes("L", (pm.width, pm.height), pm.samples)); ok += 1
            elif doc is None and p == 0:
                save(p, Image.open(io.BytesIO(data))); ok += 1
        except Exception: pass
    return (sha, ok, len(todo) - ok)

def render(nproc):
    os.makedirs(TH, exist_ok=True); os.makedirs(HD, exist_ok=True)
    rows = load_pages(); by = collections.defaultdict(list); obj = {}
    for r in rows: by[r["sha"]].append(r["page0"]); obj[r["sha"]] = r["obj"] if r["src"] == "X" else None
    jobs = [(s, sorted(set(p)), obj[s]) for s, p in by.items()]
    print("files", len(jobs), "pages", len(rows), flush=True); n = ok = bad = 0
    with Pool(nproc) as pool:
        for sha, o, b in pool.imap_unordered(work, jobs, chunksize=2):
            n += 1; ok += o; bad += b
            if n % 500 == 0: print(n, "files", ok, "rendered", bad, "missing", flush=True)
    print("done files", n, "rendered", ok, "missing", bad, flush=True)

def manifest():
    fam = catalogue_family(); l1 = {r["form_code"]: r["pulse_class"] for r in csv.DictReader(open(CATALOGUE))}
    rows = load_pages(); seen = set(); out = []
    for r in rows:
        k = page_key(r["sha"], r["page0"])
        if k in seen or not (os.path.exists(f"{TH}/{k}.jpg") and os.path.exists(f"{HD}/{k}.jpg")): continue
        seen.add(k); r["key"] = k; r["l1"] = l1.get(r["form_code"]); r["family"] = fam.get(r["form_code"], "OTHER"); r.pop("obj"); out.append(r)
    # blind keys: RCR key ids are <sha>_<page0>; Shwetha key ids <sha16>_p<page1>
    blind_pages = {}   # page key -> truth form
    for j in read_jsonl(KEY_RCR):
        if "form_code" in j: blind_pages[j["id"]] = (j["form_code"], "blind_rcr")
    x16 = {}
    for r in out:
        if r["src"] == "X": x16.setdefault(r["sha"][:16], []).append(r["sha"])
    for j in read_jsonl(KEY_X):
        s16, p = j["id"].rsplit("_p", 1)
        for sha in set(x16.get(s16, [])): blind_pages[page_key(sha, int(p) - 1)] = (j["form_code"], "blind_x")
    blind_shas = {k.rsplit("_", 1)[0] for k in blind_pages}
    # file stratum = most common form of the file's pages
    c = collections.defaultdict(collections.Counter)
    for r in out: c[r["sha"]][r["form_code"]] += 1
    strat = {s: v.most_common(1)[0][0] for s, v in c.items()}
    sp = split_files(list(c), strat, blind_shas)
    for r in out:
        r["split"] = sp[r["sha"]]; b = blind_pages.get(r["key"])
        r["blind"] = b[1] if b else None; r["blind_truth"] = b[0] if b else None
    with open(f"{DATA}/manifest.jsonl", "w") as f:
        for r in out: f.write(json.dumps(r) + "\n")
    cnt = collections.Counter(r["split"] for r in out)
    print("pages", len(out), "files", len(c), dict(cnt)); print("blind pages found", collections.Counter(r["blind"] for r in out if r["blind"]), "blind files", len(blind_shas))
    json.dump(dict(pages=len(out), files=len(c), splits=dict(cnt), forms=len({r["form_code"] for r in out}),
                   by_src=collections.Counter(r["src"] for r in out), by_decided=collections.Counter(r["decided_by"] for r in out),
                   by_family=collections.Counter(r["family"] for r in out)), open(f"{DATA}/counts.json", "w"), indent=1)

def hashes():
    """md5 of every thumbnail's bytes -> DATA/ihash.json {page key: md5}. Identical hashes = same page image uploaded under different file shas."""
    import hashlib
    out = {f[:-4]: hashlib.md5(open(f"{TH}/{f}", "rb").read()).hexdigest() for f in os.listdir(TH)}
    json.dump(out, open(f"{DATA}/ihash.json", "w")); print("hashed", len(out), "distinct", len(set(out.values())))

def manifest_grouped():
    """Same as manifest() but split by content group (files sharing any page image stay together). Writes manifest_grouped.jsonl; used for any retrain."""
    ih = json.load(open(f"{DATA}/ihash.json")); rows = [json.loads(l) for l in open(f"{DATA}/manifest.jsonl")]
    fh = collections.defaultdict(set); c = collections.defaultdict(collections.Counter)
    for r in rows: fh[r["sha"]].add(ih[r["key"]]); c[r["sha"]][r["form_code"]] += 1
    blind = {r["sha"] for r in rows if r["blind"]}; strat = {s: v.most_common(1)[0][0] for s, v in c.items()}
    sp = split_files_grouped(list(fh), strat, blind, content_groups(fh))
    with open(f"{DATA}/manifest_grouped.jsonl", "w") as f:
        for r in rows: r["split"] = sp[r["sha"]]; f.write(json.dumps(r) + "\n")
    print(collections.Counter(r["split"] for r in rows))

if __name__ == "__main__":
    if sys.argv[1] == "hash": hashes(); sys.exit()
    if sys.argv[1] == "grouped": manifest_grouped(); sys.exit()
    if sys.argv[1] == "render": render(int(sys.argv[2]) if len(sys.argv) > 2 else 12)
    else: manifest()
