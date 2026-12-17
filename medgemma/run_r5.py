"""Evaluate a round-5 (multi-task page_v1) model. The model only knows the R5 system prompt, so every task is read out of its one JSON answer.
  python medgemma/run_r5.py <name> <model_key> <gpu> [ocr|ext|blind|all]
ocr   -> OCR bake-off 200 pages, text = answer['transcription'] (raw text if the JSON does not parse); writes <WORK>/out/<name>.text.jsonl (score with the existing scorer)
ext   -> docs-api 79 pages, answer {identity, fields} -> readextract normalise -> bench keys (same as run_bench.ext)
blind -> 600 held-out r5 eval pages (images in ~/rcr/medgemma/r5eval_imgs/imgs) -> ~/rcr/medgemma/r5/out_<name>.jsonl for score_r5.py"""
import os, sys, json, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_bench as B
from classifier.ocr import common as oc, bench as obench
from classifier.bench_docsapi import common as dc, extract as dx
from classifier.readextract import schemas as rs
from classifier.readextract.extract import parse_obj
R5_SYSTEM = ("You are the page model for scanned hospital records. Return ONE JSON object with keys form_code (catalogue code or UNSURE), blank (bool), title_text, "
             "identity {patient_name, uhid, ip_no, age_years, sex, dates, issuer, relationship_marker}, fields (per-form extraction), transcription (all text in reading order, tables one row per line with ' | ').")
if os.environ.get("MG_R7") == "1":   # round-7 models were trained with the valid form codes in the system prompt (same text as mrd_synth.r7_system)
    R5_SYSTEM = R5_SYSTEM + " Valid form_code values (use exactly one, or UNSURE): " + ",".join(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema/page_v1.json")))["properties"]["form_code"]["enum"]) + "."
RUNS = B.RUNS
MAXTOK = int(os.environ.get("MG_MAXTOK", "5000"))

def recover_transcription(text):
    """Tolerant read of a (possibly truncated) page_v1 answer: the transcription string up to wherever the output was cut. None if no transcription key."""
    import re
    m = re.search(r'"transcription"\s*:\s*"', text or "")
    if not m: return None
    body = text[m.end():]; out = []; i = 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            n = body[i + 1]; out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "r": "\r"}.get(n, n)); i += 2
            if n == "u" and i + 4 <= len(body):
                try: out[-1] = chr(int(body[i:i + 4], 16)); i += 4
                except ValueError: pass
            continue
        if c == '"': break
        out.append(c); i += 1
    return "".join(out)

def ocr(name, rd, gpu, key):
    ids = [i for i, _ in obench.sample_ids(f"{oc.WORK}/sample.json")]
    path = f"{oc.WORK}/out/{name}.text.jsonl"
    if os.path.exists(path): os.remove(path)
    items = [dict(id=i, system=R5_SYSTEM, user="Process this page.", jpegs=[oc.page_jpeg(i)]) for i in ids]
    out, gpu_s = B.drive(rd, items, MAXTOK, "ocr")
    with open(os.path.expanduser(f"~/rcr/medgemma/r5_raw_{name}.jsonl"), "w") as rf:
        for r in out: rf.write(json.dumps(dict(id=r["id"], text=r["text"], finish=r["finish"], out_tok=r["out_tok"]), ensure_ascii=False) + "\n")
    bad = 0
    with open(path, "w") as f:
        for r in out:
            j = parse_obj(r["text"]); t = j.get("transcription") if isinstance(j, dict) else None
            if not isinstance(t, str):
                bad += 1; t = recover_transcription(r["text"]) if os.environ.get("MG_RECOVER") == "1" else (r["text"] if not isinstance(j, dict) else "")
                if t is None: t = ""
            f.write(json.dumps(dict(id=r["id"], text=t, in_tok=r["in_tok"], out_tok=r["out_tok"], latency_s=r["latency_s"], finish=r["finish"]), ensure_ascii=False) + "\n")
    print("ocr pages", len(out), "json without transcription", bad)
    open(f"{RUNS}/runs.jsonl", "a").write(json.dumps(dict(name=name, key=key, gpu=gpu, task="ocr", pages=len(out), gpu_s=gpu_s, ts=time.time())) + "\n")

def ext(name, rd, gpu, key):
    s = dc.sample(); ref = dc.load_stage("ext_ref")
    docs = [(i, v["l1"]) for i, v in s.items() if v["l1"] in dx.TYPES and ref.get(i, {}).get("out")]
    t_of = dict(docs)
    items = [dict(id=i, system=R5_SYSTEM, user="Process this page.", jpegs=[dc.page_jpeg(i)]) for i, _ in docs]
    out, gpu_s = B.drive(rd, items, 5000, "ext")
    for r in out:
        j = parse_obj(r["text"]); o = None
        if isinstance(j, dict) and isinstance(j.get("identity"), dict) and isinstance(j.get("fields"), dict):
            o = B.v2_to_bench(t_of[r["id"]], rs.normalize(t_of[r["id"]], {"identity": j["identity"], "fields": j["fields"]}))
        json.dump(dict(out=o, in_tok=r["in_tok"], out_tok=r["out_tok"], latency_s=r["latency_s"], error=None if o else "unparsed", raw=r["text"][:4000], finish=r["finish"]), open(dc.cache_path(f"ext_{name}", r["id"]), "w"))
    print("ext docs", len(out), "unparsed", sum(1 for r in out if not os.path.exists(dc.cache_path(f"ext_{name}", r["id"]))))
    open(f"{RUNS}/runs.jsonl", "a").write(json.dumps(dict(name=name, key=key, gpu=gpu, task="ext", pages=len(out), gpu_s=gpu_s, ts=time.time())) + "\n")

def blind(name, rd, gpu, key):
    D = os.path.expanduser("~/rcr/medgemma/r5eval_imgs/imgs")
    ids = [l.strip() for l in open(os.path.expanduser("~/rcr/medgemma/r5/eval_list.txt")) if l.strip()]
    def img(i):
        for ext in (".jpg", ".jpeg", ".png", ""):
            p = f"{D}/{i}{ext}"
            if os.path.exists(p): return open(p, "rb").read()
        raise FileNotFoundError(i)
    items = [dict(id=i, system=R5_SYSTEM, user="Process this page.", jpegs=[img(i)]) for i in ids]
    out, gpu_s = B.drive(rd, items, 5000, "blind")
    p = os.path.expanduser(f"~/rcr/medgemma/r5/out_{name}.jsonl"); bad = 0
    with open(p, "w") as f:
        for r in out:
            j = parse_obj(r["text"])
            if not isinstance(j, dict): bad += 1; j = {}
            f.write(json.dumps(dict(id=r["id"], form_code=j.get("form_code"), blank=j.get("blank"), identity=j.get("identity") if isinstance(j.get("identity"), dict) else {}, finish=r["finish"]), ensure_ascii=False) + "\n")
    print("blind pages", len(out), "unparsed", bad, "->", p)
    open(f"{RUNS}/runs.jsonl", "a").write(json.dumps(dict(name=name, key=key, gpu=gpu, task="blind", pages=len(out), gpu_s=gpu_s, ts=time.time())) + "\n")

if __name__ == "__main__":
    name, key, gpu = sys.argv[1:4]; task = sys.argv[4] if len(sys.argv) > 4 else "all"
    rd = B.reader(key, gpu)
    for t, fn in (("blind", blind), ("ocr", ocr), ("ext", ext)):
        if task in (t, "all"): fn(name, rd, gpu, key)
