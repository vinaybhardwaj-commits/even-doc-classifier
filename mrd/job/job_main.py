"""Cloud Run Job entrypoint: classify every page of this task's shard of the corpus (v2, two readings per chunk).
Env: CLOUD_RUN_TASK_INDEX / CLOUD_RUN_TASK_COUNT (set by Cloud Run), MRD_INPUT (gs path of input.jsonl), MRD_OUT (gs prefix).
Resumable: docs already recorded ok in work/v2/docs/<task>.jsonl are skipped. Output checkpoints rewrite the task objects."""
import json, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
import classify_pages as cp
import v2_common as c
TASK = int(os.environ.get("CLOUD_RUN_TASK_INDEX", "0")); COUNT = int(os.environ.get("CLOUD_RUN_TASK_COUNT", "1"))
INPUT = os.environ.get("MRD_INPUT", "work/v2/input.jsonl"); OUT = os.environ.get("MRD_OUT", "work/v2")
WORKERS = int(os.environ.get("MRD_WORKERS", "8")); NAME = f"task-{TASK:03d}"
bucket = cp.bucket

def load(path):
    b = bucket.blob(path)
    return [json.loads(l) for l in b.download_as_text().splitlines() if l.strip()] if b.exists() else []
def save(path, rows):
    bucket.blob(path).upload_from_string("".join(json.dumps(r) + "\n" for r in rows), content_type="application/x-ndjson")

docs = [d for i, d in enumerate(load(INPUT)) if i % COUNT == TASK]
pages = load(f"{OUT}/preds/{NAME}.jsonl"); drows = load(f"{OUT}/docs/{NAME}.jsonl")
done = {d["sha256"] for d in drows if d.get("ok")}
pages = [p for p in pages if p["sha256"] in done]; drows = [d for d in drows if d.get("ok")]
todo = [d for d in docs if d["sha256"] not in done]
print(f"{NAME}: {len(docs)} docs in shard, {len(done)} done, {len(todo)} to run", flush=True)
lock = threading.Lock(); k = [0]; fail = [0]

def job(r):
    rec = cp.do_doc(r)
    pp = rec.get("page_preds", []); ok = bool(pp) and len(pp) == rec.get("pages") and all(p["a"] and p["b"] for p in pp) and "errors" not in rec
    rows = [{"sha256": r["sha256"], "page": p["page"], "doc_type_flash": p["a"], "model_type": p["model_type"], "final_type": p["final_type"], "doc_type_lite": p["b"], "agree": p["agree"],
             "printed_title": p["title_a"], "printed_title_lite": p["title_b"]} for p in pp]
    with lock:
        if ok:
            pages.extend(rows)
        else:
            fail[0] += 1
        drows.append({"sha256": r["sha256"], "pages": rec.get("pages"), "ok": ok, "errors": rec.get("errors", [])[:3]} if ok else
                     {"sha256": r["sha256"], "pages": rec.get("pages"), "ok": False, "errors": rec.get("errors", ["incomplete"])[:3]})
        k[0] += 1
        if k[0] % 40 == 0:
            save(f"{OUT}/preds/{NAME}.jsonl", pages); save(f"{OUT}/docs/{NAME}.jsonl", drows); print(f"{NAME}: {k[0]}/{len(todo)} fail {fail[0]}", flush=True)

with ThreadPoolExecutor(WORKERS) as ex: list(ex.map(job, todo))
save(f"{OUT}/preds/{NAME}.jsonl", pages); save(f"{OUT}/docs/{NAME}.jsonl", drows)
print(f"{NAME}: finished, {k[0]} run, {fail[0]} failed", flush=True)
sys.exit(1 if fail[0] else 0)
