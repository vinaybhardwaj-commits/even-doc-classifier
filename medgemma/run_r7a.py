"""Round-7 step A: no-training harness fixes for page_v1 models, no retraining.
  python medgemma/run_r7a.py <name> <model_key> <gpu> blind|kn100|ext
blind : 600 blind pages, form_code constrained to the schema enum (vLLM structured output), fields forced to an object, snap-to-vocab for anything else
kn100 : 100 Kannada pages, raw JSON saved, empty transcription on a non-blank page -> second plain-prompt read (fallback)
ext   : docs-api 79 via the plain extraction prompt (same as run_bench.ext) = extraction as a second call (run run_bench.py <name> <key> A100 ext)
Env MG_GUIDED=0 turns off constrained decoding (raw-only runs)."""
import os, sys, json, io, time, statistics
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_bench as B
from run_r5 import R5_SYSTEM
from classifier.readextract.extract import parse_obj
SCH = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema/page_v1.json")))
VOCAB = SCH["properties"]["form_code"]["enum"]
def guided_schema():
    idp = SCH["properties"]["identity"]
    return {"type": "object", "required": ["form_code", "blank", "title_text", "identity", "fields", "transcription"], "additionalProperties": False,
            "properties": {"form_code": {"enum": VOCAB}, "blank": {"type": "boolean"}, "title_text": {"type": ["string", "null"]}, "identity": idp,
                           "fields": {"type": "object"}, "transcription": {"type": ["string", "null"]}}}
def snap(fc):
    if fc in VOCAB or fc is None: return fc
    from rapidfuzz import process, fuzz
    return process.extractOne(fc, VOCAB, scorer=fuzz.ratio)[0]
def drive(rd, items, max_tokens, tag, guided):
    out, gpu_s = [], 0.0
    for s in range(0, len(items), B.CHUNK):
        r = rd.run_batch.remote(items[s:s + B.CHUNK], max_tokens=max_tokens, loop_guard=True, guided_json=guided_schema() if guided else None)
        out += [dict(x, latency_s=r["wall_s"] / r["n"]) for x in r["results"]]; gpu_s += r["wall_s"]; print(tag, len(out), "/", len(items), f"wall {r['wall_s']:.0f}s", flush=True)
    return out, gpu_s
def blind(name, rd, gpu, key, guided):
    D = os.path.expanduser(os.environ.get("MG_BLIND_DIR", "~/rcr/medgemma/r5eval_imgs/imgs"))   # MG_BLIND_DIR/MG_BLIND_LIST: another page set (r7 clean blind_x subset)
    ids = [l.strip() for l in open(os.path.expanduser(os.environ.get("MG_BLIND_LIST", "~/rcr/medgemma/r5/eval_list.txt"))) if l.strip()]
    def img(i):
        for e in (".jpg", ".jpeg", ".png", ""):
            if os.path.exists(f"{D}/{i}{e}"): return open(f"{D}/{i}{e}", "rb").read()
        raise FileNotFoundError(i)
    out, gpu_s = drive(rd, [dict(id=i, system=R5_SYSTEM, user="Process this page.", jpegs=[img(i)]) for i in ids], 5000, "blind", guided)
    p = os.path.expanduser(f"~/rcr/medgemma/r5/out_{name}.jsonl"); bad = snapped = 0
    with open(p, "w") as f:
        for r in out:
            j = parse_obj(r["text"])
            if not isinstance(j, dict): bad += 1; j = {}
            fc = snap(j.get("form_code")); snapped += fc != j.get("form_code")
            f.write(json.dumps(dict(id=r["id"], form_code=fc, blank=j.get("blank"), identity=j.get("identity") if isinstance(j.get("identity"), dict) else {}, finish=r["finish"]), ensure_ascii=False) + "\n")
    print("blind pages", len(out), "unparsed", bad, "snapped", snapped, "->", p, f"gpu_s {gpu_s:.0f}")
    open(f"{B.RUNS}/runs.jsonl", "a").write(json.dumps(dict(name=name, key=key, gpu=gpu, task="blind", pages=len(out), gpu_s=gpu_s, ts=time.time())) + "\n")
def kn100(name, rd, gpu, key, guided):
    from PIL import Image
    from classifier.ocr import metrics as m
    from classifier.ocr.engines import TRANSCRIBE_PROMPT
    K = os.path.expanduser(os.environ.get("KN_DIR", "~/rcr/kn100")); ref = json.load(open(K + "/reference.json")); ids = [i for i in ref if os.path.exists(f"{K}/pages/{i}.png")]
    def jpg(i):
        b = io.BytesIO(); Image.open(f"{K}/pages/{i}.png").convert("RGB").save(b, "JPEG", quality=85); return b.getvalue()
    B.CHUNK = 24
    out, g1 = drive(rd, [dict(id=i, system=R5_SYSTEM, user="Process this page.", jpegs=[jpg(i)]) for i in ids], 5000, "kn100", guided)
    open(f"{K}/raw_{name}.jsonl", "w").write("".join(json.dumps(dict(id=r["id"], raw=r["text"], finish=r["finish"], loop=r.get("loop")), ensure_ascii=False) + "\n" for r in out))
    txt = {}
    for r in out:
        j = parse_obj(r["text"]); t = j.get("transcription") if isinstance(j, dict) and isinstance(j.get("transcription"), str) else ""
        txt[r["id"]] = (t, r["finish"], bool(r.get("loop")), bool(isinstance(j, dict) and j.get("blank")))
    emp = [i for i in ids if len(txt[i][0].strip()) < 20]; print("empty transcriptions", len(emp), "of which json-unparsed", sum(parse_obj(r["text"]) is None for r in out if r["id"] in emp), "blank=true", sum(txt[i][3] for i in emp))
    fb = {}; g2 = 0.0
    if emp:
        o2, g2 = drive(rd, [dict(id=i, system=TRANSCRIBE_PROMPT, user="Process this page.", jpegs=[jpg(i)]) for i in emp], 5000, "fallback", False)
        fb = {r["id"]: r["text"] for r in o2}
    for tag, use_fb in (("", False), ("_fb", True)):
        rows = []
        for i in ids:
            t = fb.get(i, "") if (use_fb and i in fb) else txt[i][0]
            rows.append(dict(id=i, cer=m.cer(t, ref[i]), kn_cer=m.kannada_cer(t, ref[i]), wer=m.wer(t, ref[i]), loop=txt[i][2], finish=txt[i][1]))
        kc = [x["kn_cer"] for x in rows if x["kn_cer"] is not None]
        s = dict(name=name + tag, n=len(rows), cer_mean=statistics.mean(x["cer"] for x in rows), cer_median=statistics.median(x["cer"] for x in rows), kn_cer_mean=statistics.mean(kc), kn_cer_median=statistics.median(kc),
                 cer_gt50=sum(x["cer"] > .5 for x in rows), loops=sum(x["loop"] for x in rows), at_cap=sum(x["finish"] == "length" for x in rows), empties=len(emp) if not use_fb else sum(len(fb.get(i, "").strip()) < 20 for i in emp))
        json.dump(dict(summary=s, rows=rows), open(f"{K}/scores_{name}{tag}.json", "w"), ensure_ascii=False, indent=1); print(json.dumps(s))
    open(f"{B.RUNS}/runs.jsonl", "a").write(json.dumps(dict(name=name, key=key, gpu=gpu, task="kn100", pages=len(ids), gpu_s=g1 + g2, ts=time.time())) + "\n")
if __name__ == "__main__":
    name, key, gpu, task = sys.argv[1:5]; rd = B.reader(key, gpu); g = os.environ.get("MG_GUIDED", "1") == "1"
    {"blind": blind, "kn100": kn100}[task](name, rd, gpu, key, g)
