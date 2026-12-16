"""Build the fine-tuning set from the Sonnet/Opus teacher run (rx.jsonl). Output (PHI, off-repo): ~/rcr/medgemma/train/{train,val}.jsonl + imgs/.
Split by FILE. Every bench page and every page from a bench file (OCR bake-off sample, docs-api sample, and any file in the ocr/docs-api pools' sample ids) is excluded.
  python medgemma/build_train.py [target_pages=5000] [val_files=60]
Numbers-only summary printed. Examples: READ (TRANSCRIBE_PROMPT -> teacher text) for every page; EXTRACT (v2 class prompt -> teacher JSON) for single-page documents."""
import os, sys, json, random, collections, hashlib, io, re
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PIL import Image
from classifier.ocr.engines import TRANSCRIBE_PROMPT
from classifier.readextract import schemas as rs

H = os.path.expanduser("~"); OUT = os.environ.get("MG_OUT", f"{H}/rcr/medgemma/train"); os.makedirs(f"{OUT}/imgs", exist_ok=True)
random.seed(7)

def bench_files():
    b = set()
    for p, lister in ((f"{H}/rcr/ocr_bakeoff/sample.json", lambda s: [i for k, v in s.items() if isinstance(v, list) for i in v]), (f"{H}/rcr/bench/sample.json", lambda s: list(s))):
        for i in lister(json.load(open(p))): b.add(i.rsplit("_", 1)[0])
    return b

def jl(p): return [json.loads(l) for l in open(p)]

def ingest_teach(pages_out):
    """~/rcr/teach/out_NN.jsonl (Max lanes: page_id, engine, transcription, fields, identity) -> rx-style read/extract records. Pages whose image is not under rx/pages or routed/pages are skipped."""
    import glob
    from classifier.readextract import router
    meta = json.load(open(f"{H}/rcr/teach/backlog_meta.json")) if os.path.exists(f"{H}/rcr/teach/backlog_meta.json") else {}
    shard = {}
    for f in glob.glob(f"{H}/rcr/teach/shard_*.json"):
        for x in json.load(open(f)): shard[(x["sha256"], x["page"])] = x["form_code"]
    reads, ext = {}, {}
    for f in sorted(glob.glob(f"{H}/rcr/teach/out_*.jsonl")):
        for l in open(f):
            try: r = json.loads(l)
            except Exception: continue
            i = r.get("page_id", "")
            if i.endswith(tuple(f"_s{k}" for k in range(10))) or not r.get("transcription"): continue
            path = next((p for p in (f"{H}/rcr/rx/pages/{i}.png", f"{H}/rcr/routed/pages/{i}.png") if os.path.exists(p)), None)
            if not path: continue
            sha, pg = i.rsplit("_", 1)
            form = (meta.get(i) or {}).get("form") or shard.get((sha, int(pg)))
            cls = router.resolve_class(form) if form else "OTHER"
            tx = r["transcription"]
            kn = bool(re.search("[\u0c80-\u0cff]", tx)); hw = bool(router.label_hints(form).get("handwritten")) if form else False
            pages_out[i] = {"id": i, "path": path, "file": sha}
            reads[i] = {"kind": "read", "id": i, "text": tx, "cls": cls, "flags": {"handwritten": hw, "kannada": kn}}
            if isinstance(r.get("identity"), dict) and isinstance(r.get("fields"), dict) and cls in rs.CLASS_FIELDS:
                n = rs.normalize(cls, {"identity": r["identity"], "fields": r["fields"]})
                ext[i] = {"kind": "extract", "cls": cls, "page_ids": [i], "identity": {k: {"value": v} for k, v in n["identity"].items()}, "fields": {k: {"value": v} for k, v in n["fields"].items()}}
    return reads, ext

def main(target=5000, val_files=60):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from cycle import exclusion as XL
    XLIST = XL.load(); bf = bench_files() | XLIST.files; bf16 = {x[:16] for x in bf}
    pages = {}
    for t in ("pilot", "tier1", "tier2", "tier3", "tier4"):
        p = f"{H}/rcr/rx/in/{t}.pages.jsonl"
        if os.path.exists(p):
            for r in jl(p): pages[r["id"]] = r
    rows = jl(f"{H}/rcr/rx/rx.jsonl")
    import glob
    teach_reads, teach_ext = ingest_teach(pages_extra := {})
    pages.update(pages_extra)
    reads = {}
    for r in rows:
        if r["kind"] == "read" and r.get("text") and r["id"] in pages: reads[r["id"]] = r
    reads.update(teach_reads)
    ext = {}
    ext.update(teach_ext)
    for r in rows:
        if r["kind"] == "extract" and len(r["page_ids"]) == 1: ext[r["page_ids"][0]] = r
    def fsha(i): return pages[i]["file"]
    def excluded(i): return fsha(i) in bf or fsha(i)[:16] in bf16
    cand = [i for i in reads if not excluded(i) and os.path.exists(pages[i]["path"])]
    # stratify by page type
    def stratum(i):
        r = reads[i]; f = r.get("flags") or {}
        if f.get("kannada"): return "kannada"
        if f.get("handwritten"): return "handwritten"
        return {"LAB_REPORT": "lab", "RADIOLOGY_REPORT": "report", "DIAGNOSTIC_REPORT": "report", "DISCHARGE_SUMMARY": "report", "PRESCRIPTION": "printed_rx"}.get(r["cls"], "form_chart")
    by = collections.defaultdict(list)
    for i in cand: by[stratum(i)].append(i)
    files = sorted({fsha(i) for i in cand}); random.shuffle(files)
    val_f = set(files[:val_files]); 
    quota = {"kannada": 10**9, "handwritten": 0.30, "form_chart": 0.20, "lab": 0.15, "report": 0.20, "printed_rx": 0.10}  # kannada: take all (rare)
    pick = []
    for s, ids in by.items():
        ids = [i for i in ids if fsha(i) not in val_f]; random.shuffle(ids)
        n = len(ids) if s == "kannada" else int(target * quota[s]); pick += ids[:n]
    chosen = set(pick); XL.assert_clean(pick, XLIST, 'read/extract training set')
    rest = [i for i in cand if i not in chosen and fsha(i) not in val_f and stratum(i) != "printed_rx_never"]
    random.shuffle(rest)
    pick += rest[:max(0, target - len(pick))]          # top up to the target from whatever is left (keeps natural mix of the remainder)
    XL.assert_clean(pick + [i for i in cand if fsha(i) in val_f], XLIST, 'read/extract train+val set')
    val = [i for i in cand if fsha(i) in val_f][:400]
    def emit(ids, name):
        n_r = n_e = 0; out = []
        if True:
            for i in ids:
                src = pages[i]["path"]; dst = f"{OUT}/imgs/{hashlib.sha1(i.encode()).hexdigest()[:16]}.jpg"
                if not os.path.exists(dst):
                    im = Image.open(src).convert("RGB"); s = 1600 / max(im.size)
                    if s < 1: im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
                    im.save(dst, "JPEG", quality=85)
                r = reads[i]
                out.append(dict(id=i, task="read", image=os.path.basename(dst), system=TRANSCRIBE_PROMPT, user="Process this page.", target=r["text"], stratum=stratum(i), cls=r["cls"], file=fsha(i))); n_r += 1
                e = ext.get(i)
                if e and e["cls"] in rs.CLASS_FIELDS | {"OTHER": 0}.keys() | set(rs.CLASS_FIELDS):
                    tgt = {"identity": {k: v["value"] for k, v in e["identity"].items()}, "fields": {k: v["value"] for k, v in e["fields"].items()}}
                    out.append(dict(id=i + "#x", task="extract", image=os.path.basename(dst), system=rs.system_prompt(e["cls"]), user="Extract the fields from these pages.", target=json.dumps(tgt, ensure_ascii=False), stratum=stratum(i), cls=e["cls"], file=fsha(i))); n_e += 1
        XL.write_jsonl(f"{OUT}/{name}.jsonl", out, XLIST, "read/extract " + name + " set")      # final rows, guarded
        return n_r, n_e
    tr = emit(pick, "train"); va = emit(val, "val")
    print(json.dumps(dict(candidates=len(cand), excluded_bench=sum(excluded(i) for i in reads), by_stratum_available={k: len(v) for k, v in by.items()},
                          train_pages=len(pick), train_read_extract=tr, val_pages=len(val), val_read_extract=va, train_files=len({fsha(i) for i in pick}), val_files=len(val_f),
                          bench_files=len(bf), overlap_train_bench=sum(fsha(i) in bf for i in pick)), indent=1))

if __name__ == "__main__":
    main(*(int(a) for a in sys.argv[1:]))
