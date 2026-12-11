"""Run engines over the sample. Resumable: results appended to WORK/out/<engine>.<task>.jsonl. Usage: bench.py <task: text|fields> <engine> [workers] [limit]"""
import os, sys, json, threading
from concurrent.futures import ThreadPoolExecutor
from .common import *
from . import engines

def sample_ids(path=None):
    s = json.load(open(path or os.path.join(WORK, "sample.json")))
    return [(i, k) for k, v in s.items() if isinstance(v, list) for i in v]

def run(engine, task="text", workers=6, limit=None, outdir=None, ids=None, loader=page_jpeg):
    outdir = outdir or os.path.join(WORK, "out"); os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, f"{engine.name}.{task}.jsonl")
    done = {r["id"] for r in read_jsonl(out) if "error" not in r}
    todo = [i for i, _ in (ids or sample_ids()) if i not in done][:limit]
    lock = threading.Lock(); f = open(out, "a")
    def one(i):
        r = (engine.transcribe if task == "text" else engine.fields)(loader(i)); r["id"] = i
        with lock: f.write(json.dumps(r, ensure_ascii=False) + "\n"); f.flush()
        return r
    with ThreadPoolExecutor(workers) as ex: res = list(ex.map(one, todo))
    f.close(); return sum("error" in r for r in res), len(res)

if __name__ == "__main__":
    task, name = sys.argv[1], sys.argv[2]
    w = int(sys.argv[3]) if len(sys.argv) > 3 else 6; lim = int(sys.argv[4]) if len(sys.argv) > 4 else None
    eng = engines.make(name)
    raw = lambda i: open(os.path.join(PAGES, i + ".png"), "rb").read()
    print(name, task, "errors/total", run(eng, task, w, lim, loader=raw if eng.raw else page_jpeg), flush=True)
