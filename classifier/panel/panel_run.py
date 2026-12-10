"""Run one panel model over a directory of page images (PNG/JPG) with the 142-form catalogue prompt.
Usage: panel_run.py <model> <imgdir> <out.jsonl> [--workers N] [--ids file]"""
import sys, os, json, time, argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fitz, panel, panel_cls
ap = argparse.ArgumentParser(); ap.add_argument("model"); ap.add_argument("imgdir"); ap.add_argument("out")
ap.add_argument("--workers", type=int, default=6); ap.add_argument("--ids"); a = ap.parse_args()
def jpeg(path):
    pm = fitz.Pixmap(path)
    if pm.alpha: pm = fitz.Pixmap(pm, 0)
    if max(pm.width, pm.height) > 1400:
        f = 1400 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * f), int(pm.height * f), None)
    return pm.tobytes("jpeg", jpg_quality=80)
files = {os.path.splitext(f)[0]: os.path.join(a.imgdir, f) for f in os.listdir(a.imgdir) if f.endswith((".png", ".jpg"))}
if a.ids: keep = set(open(a.ids).read().split()); files = {k: v for k, v in files.items() if k in keep}
done = {json.loads(l)["id"] for l in open(a.out) if '"error"' not in l} if os.path.exists(a.out) else set()
todo = sorted(k for k in files if k not in done)
print(a.model, len(todo), "to do", len(done), "done", flush=True)
call = panel.caller(a.model)
def one(i):
    try: b = jpeg(files[i])
    except Exception as e: return {"id": i, "error": "render " + str(e)[:80]}
    for k in range(3):
        try: c, _ = panel_cls.parse(call(b)); return {"id": i, "form_code": c}
        except Exception as e: err = str(e)[:120]; time.sleep(3 * (k + 1))
    return {"id": i, "error": err}
with ThreadPoolExecutor(a.workers) as ex, open(a.out, "a") as f:
    for n, fu in enumerate(as_completed([ex.submit(one, i) for i in todo]), 1):
        f.write(json.dumps(fu.result()) + "\n"); f.flush()
        if n % 500 == 0: print(a.model, n, flush=True)
print("DONE", a.model, flush=True)
