"""Modal CPU fan-out for synthetic Kannada pages. App mrd-synth, volume mrd-medgemma-data (assets under /data/assets, output /data/<out>/).
modal run medgemma/mrd_synth.py --out v4syn --total 20000 --chunk 250
Text pool = kn Wikipedia (CC BY-SA 4.0) + Even-internal Karya/blog text + catalogued form lines (no patient data)."""
import modal, os
app = modal.App("mrd-synth")
vol = modal.Volume.from_name("mrd-medgemma-data")
here = os.path.dirname(os.path.abspath(__file__))
img = (modal.Image.debian_slim(python_version="3.11").apt_install("libfribidi0", "libharfbuzz0b", "libraqm0").pip_install("pillow")
       .add_local_file(os.path.join(here, "synth_kn.py"), "/app/synth_kn.py")
       .add_local_file(os.path.join(here, "cycle", "exclusion.py"), "/app/exclusion.py"))

# ---- THE guarded writer: every train/val jsonl this file writes goes through _finalize (assert_clean on the FINAL mixed rows, replay rows included, then write). Do not open(...,"w") a train/val file anywhere else.
def _X():
    try: from cycle import exclusion as X
    except ImportError:
        import sys; sys.path.insert(0, "/app"); import exclusion as X
    return X

def _excl_json():
    """local side: the single exclusion list (cycle/exclusion.py), shipped to Modal as an argument"""
    import sys; sys.path.insert(0, here); return _X().load().to_json()

def _finalize(o, train, val, excl):
    X = _X(); ex = X.Excl.from_json(excl)
    X.assert_clean(list(train) + list(val), ex, "assembled set " + o)                     # both files checked before either is written
    X.write_jsonl(f"{o}/train.jsonl", train, ex, "assembled set"); X.write_jsonl(f"{o}/val.jsonl", val, ex, "assembled set")

@app.function(image=img, volumes={"/data": vol}, cpu=2, timeout=3000, max_containers=64)
def render(start: int, n: int, seed: int, out: str):
    import subprocess, glob
    pr = glob.glob("/data/assets/**/prompt.txt", recursive=True)[0]
    env = dict(os.environ, SYN_K=os.path.dirname(pr))
    o = f"/data/{out}"; os.makedirs(o, exist_ok=True)
    r = subprocess.run(["python", "/app/synth_kn.py", o, str(start), str(n), str(seed)], env=env, capture_output=True, text=True)
    if r.returncode: raise RuntimeError(r.stderr[-800:])
    vol.commit(); return n

@app.local_entrypoint()
def main(out: str = "v4syn", total: int = 20000, chunk: int = 250, seed: int = 100):
    args = [(s, min(chunk, total - s), seed + s // chunk, out) for s in range(0, total, chunk)]
    done = sum(render.starmap(args))
    print("rendered", done, "->", f"/data/{out}")


# ---- assemble round-4 set /data/v4 from v3 (replay + all Kannada), synthetic printed, Mozhi
@app.function(image=img, volumes={"/data": vol}, cpu=4, memory=8192, timeout=3000)
def assemble(excl: dict, n_replay: int = 3500, n_syn: int = 8000, n_moz_pages: int = 3000, n_moz_crops: int = 1500, out: str = "v4"):
    import json, random, shutil, os, glob
    rnd = random.Random(4); o = f"/data/{out}"; os.makedirs(o + "/imgs", exist_ok=True)
    v3 = [json.loads(l) for l in open("/data/v3/train.jsonl")]
    kn = [r for r in v3 if r.get("stratum") == "kannada"]; kn_ids = {r["id"].split("#")[0] for r in kn}
    others = [r for r in v3 if r["id"].split("#")[0] not in kn_ids]
    rnd.shuffle(others); rep = others[:n_replay]
    for r in kn + rep:
        src = f"/data/v3/imgs/{r['image']}"
        if not os.path.exists(f"{o}/imgs/{r['image']}"): shutil.copy(src, f"{o}/imgs/{r['image']}")
    syn = [json.loads(l) for f in sorted(glob.glob("/data/v4syn/synth_*.jsonl")) for l in open(f)]; rnd.shuffle(syn); syn = syn[:n_syn]
    for r in syn: shutil.copy(f"/data/v4syn/imgs/{r['image']}", f"{o}/imgs/{r['image']}")
    moz = [json.loads(l) for f in sorted(glob.glob("/data/v4moz/moz_*.jsonl")) for l in open(f)]
    mp = [r for r in moz if r["stratum"] == "kannada_moz"]; mc = [r for r in moz if r["stratum"] == "kannada_moz_crop"]; rnd.shuffle(mp); rnd.shuffle(mc)
    mz = mp[:n_moz_pages] + mc[:n_moz_crops]
    for r in mz: shutil.copy(f"/data/v4moz/imgs/{r['image']}", f"{o}/imgs/{r['image']}")
    rows = kn + rep + syn + mz; rnd.shuffle(rows)
    v3val = [json.loads(l) for l in open("/data/v3/val.jsonl")]; _finalize(o, rows, v3val, excl)
    for r in v3val:
        p = f"/data/v3/imgs/{r['image']}"
        if os.path.exists(p) and not os.path.exists(f"{o}/imgs/{r['image']}"): shutil.copy(p, f"{o}/imgs/{r['image']}")
    vol.commit()
    return dict(total=len(rows), kannada_real=len(kn), replay=len(rep), synth=len(syn), moz_pages=len(mp[:n_moz_pages]), moz_crops=len(mc[:n_moz_crops]))

@app.local_entrypoint()
def build():
    print(assemble.remote(_excl_json()))


# ---- round 5: multi-task page JSON set /data/r5 (labels from t4 /data/r5/sel.jsonl, page images already rendered to /data/r5/imgs)
R5_SYSTEM = ("You are the page model for scanned hospital records. Return ONE JSON object with keys form_code (catalogue code or UNSURE), blank (bool), title_text, "
             "identity {patient_name, uhid, ip_no, age_years, sex, dates, issuer, relationship_marker}, fields (per-form extraction), transcription (all text in reading order, tables one row per line with ' | ').")
IDK = ["patient_name", "uhid", "ip_no", "age_years", "sex", "dates", "issuer", "relationship_marker"]

def segs_for(L):
    import json
    d = lambda v: json.dumps(v, ensure_ascii=False)
    S = []
    def put(txt, tr=True): S.append((txt, 1 if tr else 0))
    put('{"form_code":'); (put(d(L["form_code"])) if "form_code" in L else put("null", False))
    put(',"blank":'); (put(d(L["blank"])) if "blank" in L else put("null", False))
    put(',"title_text":'); (put(d(L["title_text"])) if "title_text" in L else put("null", False))
    put(',"identity":{'); idn = L.get("identity") or {}
    for k, key in enumerate(IDK):
        put(("," if k else "") + d(key) + ":"); (put(d(idn[key])) if key in idn else put("null", False))
    put('},"fields":'); (put(d(L["fields"])) if "fields" in L else put("null", False))
    put(',"transcription":'); (put(d(L["transcription"])) if "transcription" in L else put("null", False)); put("}")
    return S

@app.function(image=img, volumes={"/data": vol}, cpu=4, memory=16384, timeout=3000)
def assemble_r5(excl: dict, n_syn: int = 3000, n_moz_pages: int = 1500, n_moz_crops: int = 800, out: str = "r5"):
    import json, random, shutil, os
    rnd = random.Random(55); o = f"/data/{out}"; os.makedirs(o + "/imgs", exist_ok=True)
    tr, va = [], []
    for l in open(f"{o}/sel.jsonl"):
        r = json.loads(l); i = r["id"]
        if not os.path.exists(f"{o}/imgs/{i}.jpg"): continue
        S = segs_for(r["labels"])
        row = dict(id=i, image=f"{i}.jpg", system=R5_SYSTEM, user="Process this page.", target="".join(t for t, _ in S), segments=S, stratum=r["labels"]["form_code"], file=i.rsplit("_", 1)[0], source=r.get("source"))
        (va if r["split"] == "val" else tr).append(row)
    v4 = [json.loads(x) for x in open("/data/v4/train.jsonl")]
    v4 = [r for r in v4 if r["task"] == "read"]
    real = [r for r in v4 if r.get("stratum") == "kannada"]; syn = [r for r in v4 if r["id"].startswith("syn")]
    mp = [r for r in v4 if r.get("stratum") == "kannada_moz"]; mc = [r for r in v4 if r.get("stratum") == "kannada_moz_crop"]
    for g in (syn, mp, mc): rnd.shuffle(g)
    kn = real + syn[:n_syn] + mp[:n_moz_pages] + mc[:n_moz_crops]
    for r in kn:
        dst = f"{o}/imgs/{r['image']}"
        if not os.path.exists(dst): shutil.copy(f"/data/v4/imgs/{r['image']}", dst)
        S = segs_for({"transcription": r["target"]})
        tr.append(dict(id=r["id"], image=r["image"], system=R5_SYSTEM, user="Process this page.", target="".join(t for t, _ in S), segments=S, stratum=r.get("stratum") or "kannada_synth", file=r.get("file") or "synth", source="kn"))
    rnd.shuffle(tr)
    _finalize(o, tr, va, excl)
    vol.commit()
    return dict(train=len(tr), val=len(va), kannada=len(kn), page_rows=len(tr) - len(kn))

@app.local_entrypoint()
def build_r5():
    print(assemble_r5.remote(_excl_json()))


# ---- round 6: dual-mode set /data/r6 (page_v1 rows + plain-prompt read rows), transcription loss weight, fail-loud on missing images
def segs_for6(L, tw=3.0):
    """segs_for with the transcription value weighted tw (trainer treats the flag as a per-token loss weight; 0 = masked)."""
    import json
    d = lambda v: json.dumps(v, ensure_ascii=False)
    S = []
    def put(txt, w=1.0): S.append((txt, float(w)))
    put('{"form_code":'); (put(d(L["form_code"])) if "form_code" in L else put("null", 0))
    put(',"blank":'); (put(d(L["blank"])) if "blank" in L else put("null", 0))
    put(',"title_text":'); (put(d(L["title_text"])) if "title_text" in L else put("null", 0))
    put(',"identity":{'); idn = L.get("identity") or {}
    for k, key in enumerate(IDK):
        put(("," if k else "") + d(key) + ":"); (put(d(idn[key])) if key in idn else put("null", 0))     # key present with None = explicit trained null (abstain); key absent = masked
    put('},"fields":'); (put(d(L["fields"])) if "fields" in L else put("null", 0))
    put(',"transcription":'); (put(d(L["transcription"]), tw) if "transcription" in L else put("null", 0)); put("}")
    return S

@app.function(image=img, volumes={"/data": vol}, cpu=4, memory=16384, timeout=3000)
def assemble_r6(excl: dict, n_syn: int = 3000, n_moz_pages: int = 1500, n_moz_crops: int = 800, plain_frac: float = 0.15, tw: float = 3.0, out: str = "r6"):
    import json, random, shutil, os
    rnd = random.Random(66); o = f"/data/{out}"
    tr, va, missing = [], [], []
    v4 = [json.loads(x) for x in open("/data/v4/train.jsonl")]; v4 = [r for r in v4 if r["task"] == "read"]
    sys0, user0 = v4[0]["system"], v4[0]["user"]      # the plain transcription prompt v4 was trained and benchmarked with
    for l in open(f"{o}/sel.jsonl"):
        r = json.loads(l); i = r["id"]
        if not os.path.exists(f"{o}/imgs/{i}.jpg"): missing.append(i); continue
        S = segs_for6(r["labels"], tw)
        base = dict(image=f"{i}.jpg", stratum=r["labels"]["form_code"], file=i.rsplit("_", 1)[0], source=r.get("source"))
        rows = [dict(base, id=i, system=R5_SYSTEM, user="Process this page.", target="".join(t for t, _ in S), segments=S)]
        if "transcription" in r["labels"] and rnd.random() < plain_frac:     # dual mode: keeps the plain-OCR behaviour of v4 next to the page JSON
            rows.append(dict(base, id=i + "_plain", system=sys0, user=user0, target=r["labels"]["transcription"]))
        (va if r["split"] == "val" else tr).extend(rows)
    if missing: raise RuntimeError(f"{len(missing)} selected pages have no rendered image, e.g. {missing[:3]}; render the list first")
    real = [r for r in v4 if r.get("stratum") == "kannada"]; syn = [r for r in v4 if r["id"].startswith("syn")]
    mp = [r for r in v4 if r.get("stratum") == "kannada_moz"]; mc = [r for r in v4 if r.get("stratum") == "kannada_moz_crop"]
    for g in (syn, mp, mc): rnd.shuffle(g)
    kn = real + syn[:n_syn] + mp[:n_moz_pages] + mc[:n_moz_crops]
    os.makedirs(o + "/imgs", exist_ok=True)
    for r in kn:
        dst = f"{o}/imgs/{r['image']}"
        if not os.path.exists(dst): shutil.copy(f"/data/v4/imgs/{r['image']}", dst)
        S = segs_for6({"transcription": r["target"]}, tw)
        tr.append(dict(id=r["id"], image=r["image"], system=R5_SYSTEM, user="Process this page.", target="".join(t for t, _ in S), segments=S, stratum=r.get("stratum") or "kannada_synth", file=r.get("file") or "synth", source="kn"))
        tr.append(dict(id=r["id"] + "_plain", image=r["image"], system=sys0, user=user0, target=r["target"], stratum=r.get("stratum") or "kannada_synth", file=r.get("file") or "synth", source="kn")) if rnd.random() < 0.5 else None
    rnd.shuffle(tr)
    _finalize(o, tr, va, excl)
    vol.commit()
    return dict(train=len(tr), val=len(va), kannada=len(kn), plain_rows=sum(r["id"].endswith("_plain") for r in tr), page_rows=sum(r["user"] == "Process this page." and r["source"] != "kn" for r in tr), missing=0)

@app.local_entrypoint()
def build_r6():
    print(assemble_r6.remote(_excl_json()))


# ---- round 7: page_v1 rows with the code list in the system prompt, transcription x3 on Opus-teacher pages only, `fields` never trained/shown as null, plain extraction rows kept
def r7_system(codes_csv):
    return R5_SYSTEM + " Valid form_code values (use exactly one, or UNSURE): " + codes_csv + "."

def segs_for7(L, tw=3.0):
    import json
    d = lambda v: json.dumps(v, ensure_ascii=False)
    S = []
    def put(txt, w=1.0): S.append((txt, float(w)))
    put('{"form_code":'); (put(d(L["form_code"])) if "form_code" in L else put("null", 0))
    put(',"blank":'); (put(d(L["blank"])) if "blank" in L else put("null", 0))
    put(',"title_text":'); (put(d(L["title_text"])) if "title_text" in L else put("null", 0))
    put(',"identity":{'); idn = L.get("identity") or {}
    for k, key in enumerate(IDK):
        put(("," if k else "") + d(key) + ":"); (put(d(idn[key])) if key in idn else put("null", 0))
    put('},"fields":'); (put(d(L["fields"])) if "fields" in L else put("{}", 0))        # unknown field set: an object (masked), never null
    put(',"transcription":'); (put(d(L["transcription"]), tw if L.get("label_rank", 0) >= 3 else 1.0) if "transcription" in L else put("null", 0)); put("}")
    return S

@app.function(image=img, volumes={"/data": vol}, cpu=4, memory=16384, timeout=3000)
def assemble_r7(codes_csv: str, excl: dict, n_ext: int = 2000, n_syn: int = 600, n_moz_pages: int = 400, n_moz_crops: int = 300, plain_frac: float = 0.15, tw: float = 3.0, out: str = "r7"):
    import json, random, shutil, os, collections
    rnd = random.Random(77); o = f"/data/{out}"; os.makedirs(o + "/imgs", exist_ok=True); SYS7 = r7_system(codes_csv)
    tr, va, missing = [], [], []
    v4 = [json.loads(x) for x in open("/data/v4/train.jsonl")]; v4 = [r for r in v4 if r["task"] == "read"]
    sys0, user0 = v4[0]["system"], v4[0]["user"]
    for l in open(f"{o}/sel.jsonl"):
        r = json.loads(l); i = r["id"]; src = f"/data/r6/imgs/{i}.jpg"
        if not os.path.exists(src): missing.append(i); continue
        S = segs_for7(r["labels"], tw)
        base = dict(image=f"../../r6/imgs/{i}.jpg", stratum=r["labels"]["form_code"], file=i.rsplit("_", 1)[0], source=r.get("source"))
        rows = [dict(base, id=i, system=SYS7, user="Process this page.", target="".join(t for t, _ in S), segments=S)]
        if "transcription" in r["labels"] and rnd.random() < plain_frac: rows.append(dict(base, id=i + "_plain", system=sys0, user=user0, target=r["labels"]["transcription"]))
        (va if r["split"] == "val" else tr).extend(rows)
    if missing: raise RuntimeError(f"{len(missing)} selected pages have no rendered image, e.g. {missing[:3]}")
    # plain extraction rows (the prompt docs-api / readextract use), from the v3 set: discharge summaries all, lab + prescription + others sampled
    v3 = [json.loads(x) for x in open("/data/v3/train.jsonl")]; ex = [r for r in v3 if r.get("task") == "extract"]; by = collections.defaultdict(list)
    for r in ex: by[r["cls"]].append(r)
    take = by["DISCHARGE_SUMMARY"][:700]
    for c, q in (("LAB_REPORT", 0.28), ("PRESCRIPTION", 0.28)): rnd.shuffle(by[c]); take += by[c][:int(n_ext * q)]
    rest = [r for c, v in by.items() if c not in ("DISCHARGE_SUMMARY", "LAB_REPORT", "PRESCRIPTION") for r in v]; rnd.shuffle(rest); take += rest[:max(0, n_ext - len(take))]
    for r in take:
        if not os.path.exists(f"/data/v3/imgs/{r['image']}"): missing.append(r["id"])
        tr.append(dict(id=r["id"], image="../../v3/imgs/" + r["image"], system=r["system"], user=r["user"], target=r["target"], stratum="extract_" + r["cls"], file=r.get("file") or "v3", source="v3x"))
    real = [r for r in v4 if r.get("stratum") == "kannada"]; syn = [r for r in v4 if r["id"].startswith("syn")]
    mp = [r for r in v4 if r.get("stratum") == "kannada_moz"]; mc = [r for r in v4 if r.get("stratum") == "kannada_moz_crop"]
    for g in (syn, mp, mc): rnd.shuffle(g)
    kn = real + syn[:n_syn] + mp[:n_moz_pages] + mc[:n_moz_crops]
    for r in kn:
        if not os.path.exists(f"/data/v4/imgs/{r['image']}"): missing.append(r["id"])
        S = segs_for7({"transcription": r["target"], "label_rank": 3}, tw)
        tr.append(dict(id=r["id"], image="../../v4/imgs/" + r["image"], system=SYS7, user="Process this page.", target="".join(t for t, _ in S), segments=S, stratum=r.get("stratum") or "kannada_synth", file=r.get("file") or "synth", source="kn"))
        if rnd.random() < 0.5: tr.append(dict(id=r["id"] + "_plain", image="../../v4/imgs/" + r["image"], system=sys0, user=user0, target=r["target"], stratum=r.get("stratum") or "kannada_synth", file=r.get("file") or "synth", source="kn"))
    if missing: raise RuntimeError(f"{len(missing)} images missing, e.g. {missing[:3]}")
    rnd.shuffle(tr)
    _finalize(o, tr, va, excl)
    vol.commit()
    return dict(train=len(tr), val=len(va), kannada=len(kn), ext_rows=len(take), plain_rows=sum(r["id"].endswith("_plain") for r in tr), page_rows=sum(r["system"] == SYS7 and r["source"] != "kn" for r in tr), missing=0)

@app.local_entrypoint()
def build_r7():
    import json
    codes = ",".join(json.load(open(os.path.join(here, "schema/page_v1.json")))["properties"]["form_code"]["enum"])
    print(assemble_r7.remote(codes, _excl_json()))

# ---- classifier-only cycle (TRAINING-CYCLE.md): verify a build_cls_set output uploaded to /data/<out>/{train,val}.jsonl (images referenced as ../../<dir>/<id>.jpg) before training
@app.function(image=img, volumes={"/data": vol}, cpu=2, memory=4096, timeout=1800)
def check_cls(out: str = "cls8"):
    import json, os
    o = f"/data/{out}"; os.makedirs(o + "/imgs", exist_ok=True); miss = []; n = 0
    for name in ("train", "val"):
        for l in open(f"{o}/{name}.jsonl"):
            r = json.loads(l); n += 1
            if not os.path.exists(os.path.normpath(f"{o}/imgs/{r['image']}")): miss.append(r["id"])
    if miss: raise RuntimeError(f"{len(miss)} of {n} rows have no image, e.g. {miss[:3]}; render them first")
    return dict(rows=n, missing=0)

@app.local_entrypoint()
def check_cls_set(out: str = "cls8"):
    print(check_cls.remote(out))
