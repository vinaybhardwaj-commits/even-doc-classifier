"""Round-8 classifier inference on the fixed keys (EHRC 200 + EHBR v2 200), using the exact training prompt (system text of cls/train.jsonl) and constrained form_code.
  python medgemma/r8_eval.py <name> <model_key e.g. ft/26b-r8> <gpu A100> [cls|r7]     (r7 = page_v1 prompt of round 7)
Writes ~/rcr/medgemma/r8eval/out_<name>.jsonl {id, form_code, blank, title_text, finish}. Measure only: nothing here writes training rows."""
import os, sys, json, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import run_bench as B
from classifier.readextract.extract import parse_obj
def parse_any(t):
    m = re.search(r"\{.*\}", t or "", re.S)
    try: j = json.loads(m.group(0))
    except Exception: return None
    return j if isinstance(j, dict) else None
RCR = os.path.expanduser("~/rcr"); EV = RCR + "/medgemma/r8eval"
def key_ids():
    M = [json.loads(l) for l in open(RCR + "/student/data/manifest.jsonl")]
    ehrc = [d["key"] for d in M if d.get("blind") == "blind_rcr"]
    ehbr = [l.strip() for l in open(RCR + "/medgemma/exclusion/ehbr_blind_v2_pages.txt") if l.strip()]
    return ehrc, ehbr
def find(i):
    for d in (EV + "/imgs", RCR + "/medgemma/r5eval_imgs/imgs"):
        for e in (".jpg", ".jpeg", ".png"):
            if os.path.exists(f"{d}/{i}{e}"): return open(f"{d}/{i}{e}", "rb").read()
    raise FileNotFoundError(i)
if __name__ == "__main__":
    name, key, gpu = sys.argv[1:4]; mode = sys.argv[4] if len(sys.argv) > 4 else "cls"
    ehrc, ehbr = key_ids(); ids = list(dict.fromkeys(ehbr if os.environ.get("R8_ONLY") == "ehbr" else ehrc + ehbr))
    if mode == "cls":
        system = json.loads(open(RCR + "/medgemma/r8/cls/train.jsonl").readline())["system"]
        codes = re.search(r"Valid form_code values[^:]*:\s*(.+?)\.\s*$", system, re.S).group(1).split(",")
        schema = {"type": "object", "required": ["form_code", "blank", "title_text"], "additionalProperties": False,
                  "properties": {"form_code": {"enum": codes}, "blank": {"type": "boolean"}, "title_text": {"type": ["string", "null"]}}}; mt = 400
    else:
        import run_r7a as R; from run_r5 import R5_SYSTEM; system = R5_SYSTEM; schema = R.guided_schema(); mt = 5000
    rd = B.reader(key, gpu); out, gpu_s = [], 0.0
    items = [dict(id=i, system=system, user="Process this page.", jpegs=[find(i)]) for i in ids]
    for s in range(0, len(items), 32):
        r = rd.run_batch.remote(items[s:s + 32], max_tokens=mt, loop_guard=True, guided_json=schema); out += r["results"]; gpu_s += r["wall_s"]; print(len(out), "/", len(items), flush=True)
    bad = 0
    with open(f"{EV}/out_{name}.jsonl", "w") as f:
        for r in out:
            j = parse_any(r["text"]); bad += not isinstance(j, dict); j = j if isinstance(j, dict) else {}
            f.write(json.dumps(dict(id=r["id"], form_code=j.get("form_code"), blank=j.get("blank"), title_text=j.get("title_text"), finish=r["finish"], raw=(r["text"] or "")[:300]), ensure_ascii=False) + "\n")
    print("done", len(out), "unparsed", bad, "gpu_s", round(gpu_s))
    open(f"{B.RUNS}/runs.jsonl", "a").write(json.dumps(dict(name=name, key=key, gpu=gpu, task="r8eval", pages=len(out), gpu_s=gpu_s)) + "\n")
