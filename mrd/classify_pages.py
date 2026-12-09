"""Classifier v2: classify EVERY page of a PDF. Chunks of <=8 pages, form guide in prompt, two independent readings
(gemini-3.5-flash and gemini-3.5-flash-lite), per-page agree flag. Resumable; never crashes on one bad file.
Usage: python classify_pages.py [--out FILE] [--limit N]   (default: the v1 test docs)"""
import json, sys, time, os, threading, argparse
from concurrent.futures import ThreadPoolExecutor
from google.genai import types
import v2_common as c
CHUNK = 8
MODELS = ("gemini-3.5-flash", "gemini-3.5-flash-lite")
GUIDE = json.load(open(c.GUIDE_PATH))
CODES = c.codes()
disp = {t["canonical_code"]: t["display_name"] for t in c.taxonomy()}
MENU = "\n".join(f"{k}: {disp[k]}" + (f" -- {GUIDE[k]}" if k in GUIDE else "") for k in CODES)
SCHEMA = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
    "page": {"type": "INTEGER"}, "doc_type": {"type": "STRING", "enum": CODES}, "printed_title": {"type": "STRING"}},
    "required": ["page", "doc_type", "printed_title"]}}
def prompt(n):
    return ("You classify scanned paper records from an Indian hospital's medical records department. The attached PDF has "
            f"{n} pages. Classify EACH page on its own by the form it shows (a page's type is the form printed on it, not the folder it was filed in; "
            "continuation sheets take the type of the form they continue). Use exactly one code per page from this list, with guide notes:\n" + MENU +
            f"\n\nReturn a JSON array with exactly {n} objects, one per page in order: page (1-based index within this PDF), doc_type (code), "
            "printed_title (the form title as printed on the page, or \"\" if none). Never output patient names, numbers or any identifier.")
bucket, client = c.clients()
TMAP = c.load_title_map() if os.path.exists(os.path.expanduser("~/code/even-mrd/taxonomy/title_map.csv")) or os.environ.get("MRD_TITLE_MAP") else {}
sem = {m: threading.Semaphore(8) for m in MODELS}

def read(model, pdf, n, tries=5):
    err = ""
    for a in range(tries):
        try:
            with sem[model]:
                r = client.models.generate_content(model=model, contents=[types.Part.from_bytes(data=pdf, mime_type="application/pdf"), prompt(n)],
                    config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=SCHEMA, temperature=0))
            arr = json.loads(r.text)
            by = {int(x["page"]): x for x in arr}
            if all(i in by for i in range(1, n + 1)):
                return [by[i] for i in range(1, n + 1)], ""
            err = f"bad page count {len(arr)}/{n}"
        except Exception as e:
            err = repr(e)[:160]
        time.sleep(min(60, 3 * (a + 1) ** 2))
    return None, err

def do_chunk(args):
    data, s, e = args
    pdf, _ = c.slice_pdf(data, s, e); n = e - s
    with ThreadPoolExecutor(2) as ex:
        fa, fb = [ex.submit(read, m, pdf, n) for m in MODELS]
        (a, ea), (b, eb) = fa.result(), fb.result()
    return s, n, a, b, [x for x in (ea, eb) if x]

def do_doc(r):
    rec = {k: r[k] for k in ("sha256", "label", "group")}; errs = []
    try:
        data = bucket.blob(r["object"]).download_as_bytes()
        _, total = c.slice_pdf(data, 0, 1); rec["pages"] = total
        pages = []
        for s in range(0, total, CHUNK):
            s0, n, a, b, e = do_chunk((data, s, min(total, s + CHUNK))); errs += e
            for i in range(n):
                pa = a[i] if a else None; pb = b[i] if b else None
                pages.append({"page": s0 + i + 1, "model_type": pa and pa["doc_type"], "final_type": pa and c.final_type(pa["printed_title"], pa["doc_type"], TMAP), "a": pa and pa["doc_type"], "b": pb and pb["doc_type"],
                              "title_a": pa and pa["printed_title"], "title_b": pb and pb["printed_title"],
                              "agree": bool(pa and pb and pa["doc_type"] == pb["doc_type"])})
        rec["page_preds"] = pages
    except Exception as e:
        errs.append(repr(e)[:160])
    if errs: rec["errors"] = errs
    return rec

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default=f"{c.H}/dataset/pred_v2_pages.jsonl"); ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=6); o = ap.parse_args()
    obj = {r["sha256"]: r for r in c.labels()}
    docs, seen = [], set()
    for t in c.test_rows():
        if t["sha256"] not in seen: seen.add(t["sha256"]); docs.append(obj[t["sha256"]])
    done = set()
    if os.path.exists(o.out):
        for l in open(o.out):
            d = json.loads(l)
            if "errors" not in d: done.add(d["sha256"])
    docs = [d for d in docs if d["sha256"] not in done][:o.limit]
    print(f"{len(docs)} docs to run ({len(done)} done)", flush=True)
    f = open(o.out, "a"); lock = threading.Lock(); k = [0]
    def job(r):
        rec = do_doc(r)
        with lock:
            f.write(json.dumps(rec) + "\n"); f.flush(); k[0] += 1
            if k[0] % 20 == 0: print(f"{k[0]} docs", flush=True)
    with ThreadPoolExecutor(o.workers) as ex: list(ex.map(job, docs))
    print("finished", flush=True)
