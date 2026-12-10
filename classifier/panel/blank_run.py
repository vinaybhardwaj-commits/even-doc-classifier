"""Blank vote: one non-Claude model judges blank/struck for each page image. Usage: blank_run.py <model> <imgdir> <out> [--workers N]"""
import sys, os, json, time, argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import panel, panel_run_lib
ap = argparse.ArgumentParser(); ap.add_argument("model"); ap.add_argument("imgdir"); ap.add_argument("out"); ap.add_argument("--workers", type=int, default=8); a = ap.parse_args()
files = {os.path.splitext(f)[0]: os.path.join(a.imgdir, f) for f in os.listdir(a.imgdir) if f.endswith((".png", ".jpg"))}
done = {json.loads(l)["id"] for l in open(a.out) if '"error"' not in l} if os.path.exists(a.out) else set()
todo = sorted(k for k in files if k not in done); print(a.model, len(todo), "to do", flush=True)
call = panel.caller(a.model)
def one(i):
    b = panel_run_lib.jpeg(files[i])
    for k in range(3):
        try: bl, st = panel.parse(call(b)); return {"id": i, "blank": bl, "struck": st}
        except Exception as e: err = str(e)[:120]; time.sleep(3 * (k + 1))
    return {"id": i, "error": err}
with ThreadPoolExecutor(a.workers) as ex, open(a.out, "a") as f:
    for n, fu in enumerate(as_completed([ex.submit(one, i) for i in todo]), 1):
        f.write(json.dumps(fu.result()) + "\n"); f.flush()
print("DONE", a.model, flush=True)
