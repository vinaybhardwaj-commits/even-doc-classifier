"""Round-9 inference with token log-probs (for the calibrated UNSURE). Measure only; nothing here writes training rows.
  python medgemma/r9_eval.py <name> <model_key e.g. ft/26b-c10> <set: keys|calib|unl> [A100]
keys = EHRC blind 200 + EHBR v2 200 (local images), calib = ~/rcr/medgemma/c10/cls/calib.jsonl (images fetched once from the Modal volume to ~/rcr/medgemma/c10/imgs), unl = 2,000 unlabelled rendered ehbr2 pages (volume /ehbr2/imgs).
Writes ~/rcr/medgemma/c10/eval/out_<name>_<set>.jsonl {id, form_code, blank, title_text, finish, conf_seq, conf_first, margin_first}. Exact training prompt; form_code constrained to the catalogue enum."""
import os, sys, json, re, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import run_bench as B
from r8_eval import parse_any, key_ids, find, RCR
from cycle import calibrate as CAL
C10 = RCR + "/medgemma/c10"; IM = C10 + "/imgs"; os.makedirs(IM, exist_ok=True); os.makedirs(C10 + "/eval", exist_ok=True)
def fetch(paths):
    """volume paths -> local files (threaded); skips existing"""
    import modal; from concurrent.futures import ThreadPoolExecutor
    vol = modal.Volume.from_name("mrd-medgemma-data")
    def one(p):
        d = f"{IM}/{p.strip('/').replace('/', '__')}"
        if os.path.exists(d): return d
        b = b"".join(vol.read_file(p)); open(d + ".tmp", "wb").write(b); os.replace(d + ".tmp", d); return d
    u = list(dict.fromkeys(paths))
    with ThreadPoolExecutor(12) as ex: m = dict(zip(u, ex.map(one, u)))
    return [m[p] for p in paths]
if __name__ == "__main__":
    name, key, which = sys.argv[1:4]; gpu = sys.argv[4] if len(sys.argv) > 4 else "A100"
    system = json.loads(open(RCR + "/medgemma/r8/cls/train.jsonl").readline())["system"]
    codes = re.search(r"Valid form_code values[^:]*:\s*(.+?)\.\s*$", system, re.S).group(1).split(",")
    schema = {"type": "object", "required": ["form_code", "blank", "title_text"], "additionalProperties": False, "properties": {"form_code": {"enum": codes}, "blank": {"type": "boolean"}, "title_text": {"type": ["string", "null"]}}}
    if which == "keys":
        ehrc, ehbr = key_ids(); ids = list(dict.fromkeys(ehrc + ehbr)); img = lambda i: find(i)
    elif which == "calib":
        rows = [json.loads(l) for l in open(C10 + "/cls/calib.jsonl")]; ids = [r["id"] for r in rows]; vp = {r["id"]: "/" + "/".join(r["image"].split("/")[2:]) for r in rows}
        loc = dict(zip(ids, fetch([vp[i] for i in ids]))); img = lambda i: open(loc[i], "rb").read()
    else:
        lst = [l.strip()[:-4] for l in open("/tmp/c10/ehbr2imgs.txt") if l.strip().endswith(".jpg")]; random.Random(9).shuffle(lst); ids = lst[:2000]
        loc = dict(zip(ids, fetch([f"/ehbr2/imgs/{i}.jpg" for i in ids]))); img = lambda i: open(loc[i], "rb").read()
    rd = B.reader(key, gpu); out, gpu_s = [], 0.0
    items = [dict(id=i, system=system, user="Process this page.", jpegs=[img(i)]) for i in ids]
    for s in range(0, len(items), 32):
        r = rd.run_batch.remote(items[s:s + 32], max_tokens=400, loop_guard=True, guided_json=schema, logprobs=5); out += r["results"]; gpu_s += r["wall_s"]; print(len(out), "/", len(items), flush=True)
    bad = 0
    with open(f"{C10}/eval/out_{name}_{which}.jsonl", "w") as f:
        for r in out:
            j = parse_any(r["text"]); bad += not isinstance(j, dict); j = j if isinstance(j, dict) else {}
            c = CAL.label_conf(r["text"], r.get("tok_lps")) or {}
            f.write(json.dumps(dict(id=r["id"], form_code=j.get("form_code"), blank=j.get("blank"), title_text=j.get("title_text"), finish=r["finish"], conf_seq=c.get("conf_seq"), conf_first=c.get("conf_first"), margin_first=c.get("margin_first")), ensure_ascii=False) + "\n")
    print("done", len(out), "unparsed", bad, "gpu_s", round(gpu_s))
    open(f"{B.RUNS}/runs.jsonl", "a").write(json.dumps(dict(name=name, key=key, gpu=gpu, task="c10eval-" + which, pages=len(out), gpu_s=gpu_s)) + "\n")
