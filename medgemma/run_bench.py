"""Run a Modal-served model over the OCR bake-off sample (200 pages) and/or the docs-api extraction sample (79 pages) and write
outputs in the formats the existing scorers read. Page content goes only to Modal (approved).
  python medgemma/run_bench.py <name> <model_key> <gpu> [ocr|ext|both] [limit]
name = engine label used in the result files (mg_e4b ...). model_key = e4b|26b|ctl|ft/<dir>. gpu = L40S|A10G|A100.
Also records per-run GPU seconds in ~/rcr/medgemma/runs.jsonl for $/page."""
import os, sys, json, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import modal
from classifier.ocr import common as oc, bench as obench
from classifier.ocr.engines import TRANSCRIBE_PROMPT, FIELDS_PROMPT
from classifier.bench_docsapi import common as dc, extract as dx
from classifier.readextract import schemas as rs
from classifier.readextract.extract import parse_obj
import mrd_medgemma as M

RUNS = os.path.expanduser("~/rcr/medgemma"); os.makedirs(RUNS, exist_ok=True)
CHUNK = int(os.environ.get("MG_CHUNK", "32"))

def reader(model_key, gpu):
    return modal.Cls.from_name("mrd-medgemma", {"L40S": "ReaderL40S", "A10G": "ReaderA10G", "A100": "ReaderA100"}[gpu])(key=model_key)

def drive(rd, items, max_tokens, tag):
    out, gpu_s = [], 0.0
    for s in range(0, len(items), CHUNK):
        r = rd.run_batch.remote(items[s:s + CHUNK], max_tokens=max_tokens, repetition_penalty=float(os.environ.get('MG_REP', '1.0')), loop_guard=os.environ.get('MG_LOOPGUARD', '0') == '1')
        out += [dict(x, latency_s=r["wall_s"] / r["n"]) for x in r["results"]]; gpu_s += r["wall_s"]
        print(tag, len(out), "/", len(items), f"wall {r['wall_s']:.0f}s", flush=True)
    return out, gpu_s

def ocr(name, rd, limit, gpu, key):
    ids = [i for i, _ in obench.sample_ids(f"{oc.WORK}/sample.json")][:limit]
    path = f"{oc.WORK}/out/{name}.text.jsonl"; done = {json.loads(l)["id"] for l in open(path)} if os.path.exists(path) else set()
    ids = [i for i in ids if i not in done]
    items = [dict(id=i, system=TRANSCRIBE_PROMPT, user="Process this page.", jpegs=[oc.page_jpeg(i)]) for i in ids]
    out, gpu_s = drive(rd, items, int(os.environ.get("MG_MAXTOK", "5000")), "ocr")
    with open(path, "a") as f:
        for r in out: f.write(json.dumps({k: r[k] for k in ("id", "text", "in_tok", "out_tok", "latency_s")} | {"finish": r["finish"]}, ensure_ascii=False) + "\n")
    open(f"{RUNS}/runs.jsonl", "a").write(json.dumps(dict(name=name, key=key, gpu=gpu, task="ocr", pages=len(out), gpu_s=gpu_s, ts=time.time())) + "\n")

def v2_to_bench(t, n):
    """v2 readextract schema (normalised) -> the field names the docs-api bench scorer reads. Pure re-keying."""
    i, f = n["identity"], n["fields"]
    o = dict(patient_name=i["patient_name"], uhid=i["uhid"])
    if t == "LAB_REPORT": o.update(report_date=f["report_date"] or i["document_date"], tests=[dict(name=x["param_name"], value=x["param_value"]) for x in f["tests"]])
    if t == "DISCHARGE_SUMMARY": o.update(admission_date=f["admission_date"], discharge_date=f["discharge_date"], diagnoses=f["diagnoses"], medicines=f["medicines"])
    if t == "PRESCRIPTION": o.update(doctor_name=f["doctor_name"], prescription_date=f["prescription_date"] or i["document_date"], tests_advised=f["tests"], medicines=f["medicines"])
    return o

def ext(name, rd, limit, gpu, key):
    s = dc.sample(); ref = dc.load_stage("ext_ref")
    docs = [(i, v["l1"]) for i, v in s.items() if v["l1"] in dx.TYPES and ref.get(i, {}).get("out")][:limit]
    docs = [d for d in docs if not os.path.exists(dc.cache_path(f"ext_{name}", d[0]))]
    items = [dict(id=i, system=rs.system_prompt(t), user="Extract the fields from these pages.", jpegs=[dc.page_jpeg(i)]) for i, t in docs]
    t_of = dict(docs)
    out, gpu_s = drive(rd, items, int(os.environ.get("MG_MAXTOK", "5000")), "ext")
    for r in out:
        j = parse_obj(r["text"]); o = v2_to_bench(t_of[r["id"]], rs.normalize(t_of[r["id"]], j)) if j else None
        json.dump(dict(out=o, in_tok=r["in_tok"], out_tok=r["out_tok"], latency_s=r["latency_s"], error=None if o else "unparsed", raw=r["text"][:4000], finish=r["finish"]),
                  open(dc.cache_path(f"ext_{name}", r["id"]), "w"))
    open(f"{RUNS}/runs.jsonl", "a").write(json.dumps(dict(name=name, key=key, gpu=gpu, task="ext", pages=len(out), gpu_s=gpu_s, ts=time.time())) + "\n")

if __name__ == "__main__":
    name, key, gpu = sys.argv[1:4]; task = sys.argv[4] if len(sys.argv) > 4 else "both"; limit = int(sys.argv[5]) if len(sys.argv) > 5 else None
    rd = reader(key, gpu)
    if task in ("ocr", "both"): ocr(name, rd, limit, gpu, key)
    if task in ("ext", "both"): ext(name, rd, limit, gpu, key)
