"""Patient/hospital identity from page 1 of every scanned file (Gemini on Vertex). Usage: id_extract.py REGION PARITY OUT
Reads ~/rcr/id_files.jsonl {sha256, object, src}; page 1 from ~/rcr/routed/pages/<sha>_0000.png when present, else downloads
the object from the mirror bucket and renders page 1. Output rows: sha256, uhid, ip_number, patient_name, age_sex, hospital,
document_date. Resumable."""
import json, os, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed
import fitz
from google import genai
from google.genai import types
from google.cloud import storage
REGION, PARITY, OUT = sys.argv[1], int(sys.argv[2]), sys.argv[3]
H = os.path.expanduser("~/rcr")
rows = [json.loads(l) for l in open(os.environ.get("ID_FILES", f"{H}/id_files.jsonl"))]
rows = [r for r in rows if int(r["sha256"][-1], 16) % 2 == PARITY]
done = set()
if os.path.exists(OUT):
    for l in open(OUT):
        try:
            j = json.loads(l)
            if "error" not in j: done.add(j["sha256"])
        except Exception: pass
todo = [r for r in rows if r["sha256"] not in done]
print(REGION, "todo", len(todo), "done", len(done), flush=True)
cli = genai.Client(vertexai=True, project="clinical-infra", location=REGION, http_options=types.HttpOptions(timeout=90_000))
bucket = storage.Client(project="clinical-infra").bucket("clinical-infra-mrd-drive-mirror")
PROMPT = ("These are the pages (up to 15) of one scanned hospital record. Identify the PATIENT the record is about (not a relative, attender, witness, guardian or doctor who signs or is named). Use whichever page shows it most clearly (printed header, sticker, label or handwritten field). "
          "Answer with JSON only: {\"uhid\": \"\", \"ip_number\": \"\", \"patient_name\": \"\", \"age_sex\": \"\", "
          "\"hospital\": \"hospital name and branch as printed\", \"document_date\": \"YYYY-MM-DD or empty\"}. "
          "Copy values exactly as written; leave a field empty if it is not on the page. Do not guess.")
def shrink(pm):
    if max(pm.width, pm.height) > 1400:
        f = 1400 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * f), int(pm.height * f), None)
    if pm.alpha or pm.n > 3: pm = fitz.Pixmap(fitz.csRGB, pm)
    return pm.tobytes("jpeg", jpg_quality=75)
def img(r):
    out = []
    for i in range(15):
        p = f"{H}/routed/pages/{r['sha256']}_{i:04d}.png"
        if os.path.exists(p): out.append(shrink(fitz.Pixmap(p)))
    if out: return out
    data = bucket.blob(r["object"]).download_as_bytes()
    try:
        d = fitz.open(stream=data, filetype="pdf")
        for i in range(min(15, d.page_count)): out.append(shrink(d[i].get_pixmap(dpi=110)))
    except Exception:
        try: out.append(shrink(fitz.Pixmap(data)))
        except Exception: return None
    return out or None
def one(r):
    try:
        b = img(r)
        if not b: return {"sha256": r["sha256"], "src": r["src"], "error": "no page"}
        for a in range(3):
            try:
                resp = cli.models.generate_content(model="gemini-3.5-flash", contents=[types.Part.from_bytes(data=x, mime_type="image/jpeg") for x in b] + [PROMPT],
                                                   config=types.GenerateContentConfig(response_mime_type="application/json", max_output_tokens=2048))
                j = json.loads(resp.text); j = j[0] if isinstance(j, list) else j
                return {"sha256": r["sha256"], "src": r["src"], **{k: str(j.get(k, ""))[:120] for k in ("uhid", "ip_number", "patient_name", "age_sex", "hospital", "document_date")}}
            except Exception as e:
                err = repr(e)[:200]; time.sleep(3 * (a + 1))
        return {"sha256": r["sha256"], "src": r["src"], "error": err}
    except Exception as e:
        return {"sha256": r["sha256"], "src": r["src"], "error": repr(e)[:200]}
lock = threading.Lock(); n = 0
with open(OUT, "a") as f, ThreadPoolExecutor(32) as ex:
    for fu in as_completed([ex.submit(one, r) for r in todo]):
        with lock:
            f.write(json.dumps(fu.result(), ensure_ascii=False) + "\n"); f.flush(); n += 1
            if n % 500 == 0: print(REGION, n, flush=True)
print("DONE", REGION, flush=True)
