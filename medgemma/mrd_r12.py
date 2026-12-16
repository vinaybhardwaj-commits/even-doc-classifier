"""Round 12 (Kannada) on Modal CPU: render our own Kannada pages, extract Nayana pages, assemble /data/r12/{train,val,holdout}.jsonl through the guarded writer (cycle.exclusion on the FINAL mixed rows).
  python medgemma/build_r12.py                                                    # local: own pages + 10% file holdout -> ~/rcr/medgemma/r12
  modal run medgemma/mrd_r12.py::render_own                                       # page images for the own pages -> /data/r12/imgs/<id>.jpg
  modal run medgemma/mrd_r12.py::nayana                                           # Nayana (ungated corpus) sample -> /data/r12/imgs/nay_*.jpg + /data/r12/nayana.jsonl
  modal run medgemma/mrd_r12.py::assemble                                         # mix -> /data/r12/train.jsonl, val.jsonl, holdout.jsonl, mix.json
The mix is recorded in mix.json (rows per source). Own scans are repeated x OWN_REP and carry the x3 transcription weight; everything else is support."""
import modal, os, json
app = modal.App("mrd-r12")
here = os.path.dirname(os.path.abspath(__file__)); R = os.path.expanduser("~/rcr")
vol = modal.Volume.from_name("mrd-medgemma-data"); kvol = modal.Volume.from_name("mrd-kannada-data")
img = (modal.Image.debian_slim(python_version="3.11").pip_install("pymupdf", "google-cloud-storage", "pillow", "pyarrow")
       .add_local_file(os.path.join(here, "cycle", "exclusion.py"), "/app/exclusion.py").add_local_file(os.path.join(here, "mrd_synth.py"), "/app/mrd_synth.py")
       .add_local_file(os.path.join(here, "synth_kn.py"), "/app/synth_kn.py"))
OUT = "r12"

@app.function(image=img, volumes={"/data": vol}, secrets=[modal.Secret.from_name("mrd-gcs")], cpu=2, memory=4096, timeout=3000, max_containers=48)
def render(ids: list, idx: dict):
    import fitz, io, collections
    from google.oauth2 import service_account
    from google.cloud import storage
    from PIL import Image
    fitz.TOOLS.mupdf_display_errors(False)
    cred = service_account.Credentials.from_service_account_info(json.loads(os.environ["GCS_KEY_JSON"]))
    b = storage.Client(project="clinical-infra", credentials=cred).bucket("clinical-infra-mrd-drive-mirror")
    o = f"/data/{OUT}/imgs"; os.makedirs(o, exist_ok=True); by = collections.defaultdict(list)
    for i in ids: by[i.rsplit("_", 1)[0]].append(i)
    ok, bad = 0, []
    for sha, pages in by.items():
        try:
            data = b.blob(idx[sha]).download_as_bytes(); doc = None
            try: doc = fitz.open(stream=data, filetype="pdf")
            except Exception: pass
            for i in pages:
                dst = f"{o}/{i}.jpg"
                if os.path.exists(dst): ok += 1; continue
                try:
                    pm = doc[int(i.rsplit("_", 1)[1])].get_pixmap(dpi=120) if doc else fitz.Pixmap(data)       # same render as r5/r6/r7 and kn100
                    if max(pm.width, pm.height) > 1600: k = 1600 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * k), int(pm.height * k), None)
                    if pm.alpha or pm.n > 3: pm = fitz.Pixmap(fitz.csRGB, pm)
                    Image.open(io.BytesIO(pm.tobytes("png"))).convert("RGB").save(dst, "JPEG", quality=85); ok += 1
                except Exception as e: bad.append((i, repr(e)[:60]))
        except Exception as e: bad += [(i, repr(e)[:60]) for i in pages]
    vol.commit(); return ok, bad[:5], len(bad)

@app.local_entrypoint()
def render_own(chunk: int = 60):
    ids = [l.strip() for l in open(f"{R}/medgemma/r12/render_list.txt") if l.strip()]; idx = json.load(open(f"{R}/teach/obj_index.json")); by = {}
    for i in ids: by.setdefault(i.rsplit("_", 1)[0], []).append(i)
    groups, cur = [], []
    for s, ps in by.items():
        cur += ps
        if len(cur) >= chunk: groups.append(cur); cur = []
    if cur: groups.append(cur)
    ok = nb = 0
    for o, bad, n in render.starmap([(g, {i.rsplit("_", 1)[0]: idx[i.rsplit("_", 1)[0]] for i in g}) for g in groups], order_outputs=False):
        ok += o; nb += n
        if bad: print("bad", bad[:2])
    print("rendered", ok, "bad", nb, "of", len(ids))

@app.function(image=img, volumes={"/data": vol, "/k": kvol}, cpu=4, memory=16384, timeout=3000)
def nayana_extract(n_files: int = 8, per_file: int = 90, seed: int = 12):
    """Nayana OCR corpus (CC BY-NC-4.0, ungated kn/ parquet): the page image shows the translated Kannada text, so region texts joined in region order are a clean (synthetic) transcription."""
    import glob, io, random, re, pyarrow.parquet as pq
    from PIL import Image
    KN = re.compile(r"[ಀ-೿]"); rnd = random.Random(seed); fs = sorted(glob.glob("/k/nayana_corpus/**/*.parquet", recursive=True)); rnd.shuffle(fs); rows = []
    os.makedirs(f"/data/{OUT}/imgs", exist_ok=True)
    for f in fs[:n_files]:
        pf = pq.ParquetFile(f); got = 0
        for g in range(pf.num_row_groups):
            for r in pf.read_row_group(g).to_pylist():
                if got >= per_file: break
                regs = sorted(r.get("regions.json") or [], key=lambda x: x.get("region_id", 0)); t = "\n".join((x.get("translated_text") or "").strip() for x in regs if (x.get("translated_text") or "").strip())
                k = len(KN.findall(t))
                if k < 80 or len(t) > 2200 or k < 0.5 * len(re.sub(r"\s", "", t)): continue
                key = f"syn9{len(rows):05d}nay_{os.path.basename(f)[:-8]}_{r['__key__']}"   # syn<digit> prefix: external page, no patient data (exclusion.py treats it as provably not one of our files)
                im = Image.open(io.BytesIO(r["jpg"]["bytes"])).convert("RGB")
                if max(im.size) > 1600: s = 1600 / max(im.size); im = im.resize((int(im.width * s), int(im.height * s)))
                im.save(f"/data/{OUT}/imgs/{key}.jpg", "JPEG", quality=85); rows.append(dict(id=key, transcription=t, kn_chars=k)); got += 1
            if got >= per_file: break
    json.dump(rows, open(f"/data/{OUT}/nayana.json", "w"), ensure_ascii=False); vol.commit(); return len(rows)

@app.local_entrypoint()
def nayana(): print(nayana_extract.remote())

@app.function(image=img, volumes={"/data": vol}, cpu=4, memory=16384, timeout=3000)
def assemble_r12(codes_csv: str, excl: dict, own: list, sizes: dict):
    import sys, random, collections
    sys.path.insert(0, "/app"); import mrd_synth as S
    rnd = random.Random(1212); o = f"/data/{OUT}"; os.makedirs(o + "/imgs", exist_ok=True); SYS7 = S.r7_system(codes_csv); tw = 3.0
    v4 = [json.loads(x) for x in open("/data/v4/train.jsonl")]; rd = [r for r in v4 if r["task"] == "read"]; sys0, user0 = rd[0]["system"], rd[0]["user"]
    tr, va, ho, missing, mix = [], [], [], [], collections.Counter()
    def add(row, src): tr.append(dict(row, source=src)); mix[src] += 1
    # 1. our own scans (highest weight): page JSON row x OWN_REP (the transcription x3 weight is in the segments) + plain read row for half of them
    for r in own:
        p = f"{o}/imgs/{r['id']}.jpg"
        if not os.path.exists(p): missing.append(r["id"]); continue
        L = {"transcription": r["transcription"], "label_rank": 3 if r["mix"].startswith("opus") else 2}; Sg = S.segs_for7(L, tw)
        base = dict(image=f"{r['id']}.jpg", stratum="own_kannada", file=r["file"])
        if r["split"] == "holdout": ho.append(dict(id=r["id"], file=r["file"], image=f"{r['id']}.jpg", r7_seen=r.get("r7_seen", False), reference=r["transcription"])); continue
        for k in range(sizes["own_rep"]): add(dict(base, id=r["id"] + (f"_r{k}" if k else ""), system=SYS7, user="Process this page.", target="".join(t for t, _ in Sg), segments=Sg), "own")
        if rnd.random() < 0.5: add(dict(base, id=r["id"] + "_plain", system=sys0, user=user0, target=r["transcription"]), "own")
    if missing: raise RuntimeError(f"{len(missing)} own pages have no rendered image, e.g. {missing[:3]}")
    # 2. earlier real Kannada pages already on the volume (v4 'kannada': Opus reads, rendered); not the holdout files (own list says which files are held out)
    held = {r["file"] for r in own if r["split"] == "holdout"}; have = {r["id"] for r in own}
    for r in [r for r in rd if r.get("stratum") == "kannada"]:
        if r.get("file") in held or r["id"] in have or not os.path.exists(f"/data/v4/imgs/{r['image']}"): continue
        Sg = S.segs_for7({"transcription": r["target"], "label_rank": 3}, tw)
        add(dict(id=r["id"], image="../../v4/imgs/" + r["image"], system=SYS7, user="Process this page.", target="".join(t for t, _ in Sg), segments=Sg, stratum="kannada", file=r.get("file") or "v4"), "own_prev")
    # 3. external support: synthetic printed pages, Mozhi page compositions + word crops, Nayana pages
    syn = [r for r in rd if r["id"].startswith("syn")]; mp = [r for r in rd if r.get("stratum") == "kannada_moz"]; mc = [r for r in rd if r.get("stratum") == "kannada_moz_crop"]
    for g in (syn, mp, mc): rnd.shuffle(g)
    nay = json.load(open(f"{o}/nayana.json")) if os.path.exists(f"{o}/nayana.json") else []
    ext = [(r, "synth", "v4") for r in syn[:sizes["syn"]]] + [(r, "mozhi", "v4") for r in mp[:sizes["moz"]]] + [(r, "mozhi_crop", "v4") for r in mc[:sizes["crop"]]]
    for r, src, _ in ext:
        if not os.path.exists(f"/data/v4/imgs/{r['image']}"): missing.append(r["id"]); continue
        Sg = S.segs_for7({"transcription": r["target"], "label_rank": 3}, tw)
        add(dict(id=r["id"], image="../../v4/imgs/" + r["image"], system=SYS7, user="Process this page.", target="".join(t for t, _ in Sg), segments=Sg, stratum=r.get("stratum") or "kannada_synth", file=r.get("file") or "synth"), src)
        if rnd.random() < 0.5: add(dict(id=r["id"] + "_plain", image="../../v4/imgs/" + r["image"], system=sys0, user=user0, target=r["target"], stratum=r.get("stratum") or "kannada_synth", file=r.get("file") or "synth"), src)
    for r in nay[:sizes["nayana"]]:
        Sg = S.segs_for7({"transcription": r["transcription"], "label_rank": 2}, tw)
        add(dict(id=r["id"], image=f"{r['id']}.jpg", system=SYS7, user="Process this page.", target="".join(t for t, _ in Sg), segments=Sg, stratum="kannada_nayana", file=r["id"]), "nayana")
    # 4. replay of round 7 non-Kannada rows (keeps form / identity / extraction skills; the form-type check must not drop > 1 point)
    r7 = [json.loads(x) for x in open("/data/r7/train.jsonl")]; page = [r for r in r7 if r.get("source") in ("ehrc", "ehbr") and not r["id"].endswith("_plain")]; exr = [r for r in r7 if r.get("source") == "v3x"]
    rnd.shuffle(page); rnd.shuffle(exr)
    for r in page[:sizes["replay_page"]] + exr[:sizes["replay_ext"]]: add(dict(r, image=r["image"]), "replay_" + str(r.get("source")))
    if missing: raise RuntimeError(f"{len(missing)} images missing, e.g. {missing[:3]}")
    X = S._X(); exx = X.Excl.from_json(excl); dropped = collections.Counter()      # support rows that sit in a file on the (since grown) exclusion list are dropped, counted; _finalize below still hard-stops on anything left
    keep = []
    for r in tr:
        if r["source"] == "own": keep.append(r)
        elif exx.hit(r): dropped[r["source"]] += 1
        else: keep.append(r)
    tr = keep
    for r in tr:       # every image must exist (relative to /data/r12/imgs)
        if not os.path.exists(os.path.normpath(f"{o}/imgs/{r['image']}")): missing.append(r["id"])
    if missing: raise RuntimeError(f"{len(missing)} rows without image, e.g. {missing[:3]}")
    # validation: 4% of non-own rows' pages by file (small; the real evals are kn100 + kn-own-holdout + EHRC blind key)
    files = sorted({r["file"] for r in tr if r["source"].startswith("replay") and r["source"] != "replay_v3x"}); rnd.shuffle(files); vf = set(files[:40])
    va = [r for r in tr if r["file"] in vf and r["source"].startswith("replay")]; tr = [r for r in tr if not (r["file"] in vf and r["source"].startswith("replay"))]
    rnd.shuffle(tr); S._finalize(o, tr, va, excl)
    X.write_jsonl(f"{o}/holdout_ref.jsonl", ho, exx, "r12 holdout reference rows")   # eval rows must not hit the exclusion list either
    rep = dict(train=len(tr), val=len(va), holdout=len(ho), mix=dict(Counter_(r["source"] for r in tr)), dropped_by_exclusion=dict(dropped), own_pages_train=len({r["id"].split("_r")[0].replace("_plain", "") for r in tr if r["source"] == "own"}), sizes=sizes)
    json.dump(rep, open(f"{o}/mix.json", "w"), indent=1); vol.commit(); return rep

def Counter_(it):
    import collections; return collections.Counter(it)

@app.local_entrypoint()
def assemble(own_rep: int = 2, syn: int = 1500, moz: int = 600, crop: int = 400, nayana_n: int = 600, replay_page: int = 2500, replay_ext: int = 700):
    sys_ = __import__("sys"); sys_.path.insert(0, here)
    from cycle import exclusion as X
    codes = ",".join(json.load(open(os.path.join(here, "schema/page_v1.json")))["properties"]["form_code"]["enum"])
    own = [dict(json.loads(l), split="train") for l in open(f"{R}/medgemma/r12/own_train.jsonl")] + [dict(json.loads(l), split="holdout") for l in open(f"{R}/medgemma/r12/own_holdout.jsonl")]
    print(assemble_r12.remote(codes, X.load(R).to_json(), own, dict(own_rep=own_rep, syn=syn, moz=moz, crop=crop, nayana=nayana_n, replay_page=replay_page, replay_ext=replay_ext)))
