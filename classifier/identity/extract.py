"""Per-file identity reader (Gemini on Vertex). Page 1, plus page 2 when page 1 has no UHID.
CLI: python -m classifier.identity.extract --in files.jsonl --out ids.jsonl [--regions us-central1,europe-west4]
Input rows: {sha256, object, src}; output rows: sha256, src, uhid, ip_number, patient_name, age_sex, hospital,
document_date, pages_read (or error). Resumable: rows already in --out without 'error' are skipped.
max_output_tokens=2048: 400 returned empty JSON."""
import argparse, json, os, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed

FIELDS = ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date")
MODEL, MAX_TOKENS = "gemini-3.5-flash", 2048
PROMPT = ("This is page {n} of a scanned hospital record. Read the patient identity printed or handwritten on it. "
          "Answer with JSON only: {{\"uhid\": \"\", \"ip_number\": \"\", \"patient_name\": \"\", \"age_sex\": \"\", "
          "\"hospital\": \"hospital name and branch as printed\", \"document_date\": \"YYYY-MM-DD or empty\"}}. "
          "Copy values exactly as written; leave a field empty if it is not on the page. Do not guess.")


def parse_reply(text):
    j = json.loads(text)
    j = j[0] if isinstance(j, list) and j else j
    if not isinstance(j, dict): raise ValueError("reply is not an object")
    return {k: str(j.get(k) or "")[:120] for k in FIELDS}


def read_identity(page_images, generate, retries=3, sleep=time.sleep):
    """page_images: callable n -> jpeg bytes|None (1-based). generate: (jpeg, prompt) -> reply text."""
    out, read = {k: "" for k in FIELDS}, 0
    for n in (1, 2):
        img = page_images(n)
        if not img: break
        err = None
        for a in range(retries):
            try:
                got = parse_reply(generate(img, PROMPT.format(n=n))); break
            except Exception as e:
                err = repr(e)[:200]; got = None; sleep(3 * (a + 1))
        if got is None: raise RuntimeError(err)
        read = n
        if n == 1: out = got
        else:  # page 2 only fills what page 1 lacked
            for k in FIELDS: out[k] = out[k] or got[k]
        if out["uhid"]: break
    if not read: raise LookupError("no page")
    return {**out, "pages_read": read}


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
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
