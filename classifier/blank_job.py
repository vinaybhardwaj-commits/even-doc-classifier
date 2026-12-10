"""Batch blank-page check: for each {sha256, page} render the page from the mirror bucket and run blank.py.

Input: JSONL of {"sha256": ..., "page": N}. Output: JSONL, one row per input page, with blank,
struck_through, source (pixel|model|unsure|error) and ink. Resumable: pages with a non-error row are skipped;
errored pages are retried and the retry is appended, so the LAST row per (sha256, page) wins (use load_last).
The bucket reader is injectable (`fetch`) so tests run without GCP.

  python classifier/blank_job.py pages.jsonl out.jsonl [--no-model]
"""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
import blank

BUCKET = "clinical-infra-mrd-drive-mirror"


def gcs_fetch(sha256):
    from google.cloud import storage
    b = storage.Client(project="clinical-infra").bucket(BUCKET)
    return b.blob(f"objects/{sha256}.pdf").download_as_bytes()


def load_last(path):
    """Read an output file; for a retried page the last row wins."""
    last = {}
    for l in open(path):
        r = json.loads(l)
        last[(r["sha256"], r["page"])] = r
    return last


def run(items, out_path, fetch=gcs_fetch, client=None, use_model=True, classify=blank.classify_page):
    done = set()
    if os.path.exists(out_path):
        done = {k for k, r in load_last(out_path).items() if r.get("source") != "error"}
    cache = {}
    n = 0
    with open(out_path, "a") as fh:
        for it in items:
            key = (it["sha256"], it["page"])
            if key in done:
                continue
            row = {"sha256": it["sha256"], "page": it["page"]}
            try:
                if it["sha256"] not in cache:
                    cache.clear()  # keep one document in memory
                    cache[it["sha256"]] = fetch(it["sha256"])
                row.update(classify(cache[it["sha256"]], it["page"], client=client, use_model=use_model))
            except Exception as e:
                row.update(blank=None, struck_through=None, source="error", error=type(e).__name__)
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            n += 1
    return n


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pages"); ap.add_argument("out"); ap.add_argument("--no-model", action="store_true")
    a = ap.parse_args()
    items = [json.loads(l) for l in open(a.pages) if l.strip()]
    print("wrote", run(items, a.out, use_model=not a.no_model), "rows")
