"""Per-file identity reader (Gemini on Vertex). Every page (per-page identity, so mixed scans can be flagged).
CLI: python -m classifier.identity.extract --in files.jsonl --out ids.jsonl [--regions us-central1,europe-west4]
Input rows: {sha256, object, src}; output rows: sha256, src, uhid, ip_number, patient_name, age_sex, hospital,
document_date, pages_read, pages[] (or error). Resumable: rows already in --out without 'error' are skipped.
max_output_tokens=2048: 400 returned empty JSON."""
import argparse, json, os, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed

FIELDS = ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date", "dob", "mobile")
MODEL, MAX_TOKENS = "gemini-3.5-flash", 2048
PROMPT = ("This is page {n} of a scanned hospital record. Read the patient identity printed or handwritten on it. "
          "Answer with JSON only: {{\"uhid\": \"\", \"ip_number\": \"\", \"patient_name\": \"\", \"age_sex\": \"\", "
          "\"hospital\": \"hospital name and branch as printed\", \"document_date\": \"YYYY-MM-DD or empty\", "
          "\"dob\": \"patient date of birth YYYY-MM-DD or empty\", \"mobile\": \"patient mobile number as printed or empty\"}}. "
          "Copy values exactly as written; leave a field empty if it is not on the page. Do not guess.")


def parse_reply(text):
    j = json.loads(text)
    j = j[0] if isinstance(j, list) and j else j
    if not isinstance(j, dict): raise ValueError("reply is not an object")
    return {k: str(j.get(k) or "")[:120] for k in FIELDS}


def read_identity(page_images, generate, retries=3, sleep=time.sleep, max_pages=40):
    """page_images: callable n -> jpeg bytes|None (1-based). generate: (jpeg, prompt) -> reply text.
    Reads every page (up to max_pages) so mixed-patient scans can be flagged. File-level fields come from page 1;
    while no UHID has been found, empty fields are filled from the following pages. 'pages' holds each page's own read."""
    pages = []
    for n in range(1, max_pages + 1):
        img = page_images(n)
        if not img: break
        got, err = None, None
        for a in range(retries):
            try:
                got = parse_reply(generate(img, PROMPT.format(n=n))); break
            except Exception as e:
                err = repr(e)[:200]; sleep(3 * (a + 1))
        if got is None: raise RuntimeError(err)
        pages.append({"page": n, **got})
    if not pages: raise LookupError("no page")
    out = {k: pages[0][k] for k in FIELDS}
    for p in pages[1:]:
        if out["uhid"]: break
        for k in FIELDS: out[k] = out[k] or p[k]
    return {**out, "pages_read": len(pages), "pages": pages}


def compact(path):
    """Keep one row per sha256 (a success beats an error; later beats earlier). Rewrites the file atomically."""
    if not os.path.exists(path): return
    best = {}
    for l in open(path):
        try: j = json.loads(l)
        except Exception: continue
        old = best.get(j["sha256"])
        if old is None or "error" not in j or "error" in old: best[j["sha256"]] = j
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        for j in best.values(): f.write(json.dumps(j, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def render_pages(data):
    import fitz
    def get(n):
        try:
            d = fitz.open(stream=data, filetype="pdf")
            if d.page_count < n: return None
            pm = d[n - 1].get_pixmap(dpi=110)
        except Exception:
            if n > 1: return None
            try: pm = fitz.Pixmap(data)
            except Exception: return None
        if max(pm.width, pm.height) > 1400:
            f = 1400 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * f), int(pm.height * f), None)
        if pm.alpha or pm.n > 3: pm = fitz.Pixmap(fitz.csRGB, pm)
        return pm.tobytes("jpeg", jpg_quality=80)
    return get


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--regions", default="us-central1,europe-west4"); ap.add_argument("--project", default="clinical-infra")
    ap.add_argument("--bucket", default="clinical-infra-mrd-drive-mirror"); ap.add_argument("--workers", type=int, default=32)
    a = ap.parse_args()
    from google import genai
    from google.genai import types
    from google.cloud import storage
    regions = a.regions.split(",")
    clients = [genai.Client(vertexai=True, project=a.project, location=r, http_options=types.HttpOptions(timeout=90_000)) for r in regions]
    bucket = storage.Client(project=a.project).bucket(a.bucket)
    rows = [json.loads(l) for l in open(a.inp) if l.strip()]
    compact(a.out)
    done = set()
    if os.path.exists(a.out):
        for l in open(a.out):
            try:
                j = json.loads(l)
                if "error" not in j: done.add(j["sha256"])
            except Exception: pass
    todo = [r for r in rows if r["sha256"] not in done]
    print("todo", len(todo), "done", len(done), flush=True)

    def one(r):
        cli = clients[int(r["sha256"][-1], 16) % len(clients)]
        def gen(img, prompt):
            return cli.models.generate_content(model=MODEL, contents=[types.Part.from_bytes(data=img, mime_type="image/jpeg"), prompt],
                config=types.GenerateContentConfig(response_mime_type="application/json", max_output_tokens=MAX_TOKENS)).text
        try:
            return {"sha256": r["sha256"], "src": r.get("src", ""), **read_identity(render_pages(bucket.blob(r["object"]).download_as_bytes()), gen)}
        except Exception as e:
            return {"sha256": r["sha256"], "src": r.get("src", ""), "error": repr(e)[:200]}
    lock, n = threading.Lock(), 0
    with open(a.out, "a") as f, ThreadPoolExecutor(a.workers) as ex:
        for fu in as_completed([ex.submit(one, r) for r in todo]):
            with lock:
                f.write(json.dumps(fu.result(), ensure_ascii=False) + "\n"); f.flush(); n += 1
                if n % 500 == 0: print(n, flush=True)
    compact(a.out)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
