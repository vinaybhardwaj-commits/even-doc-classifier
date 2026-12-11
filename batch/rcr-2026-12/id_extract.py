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
rows = [json.loads(l) for l in open(f"{H}/id_files.jsonl")]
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
PROMPT = ("This is page 1 of a scanned hospital record. Read the patient identity printed or handwritten on it. "
          "Answer with JSON only: {\"uhid\": \"\", \"ip_number\": \"\", \"patient_name\": \"\", \"age_sex\": \"\", "
          "\"hospital\": \"hospital name and branch as printed\", \"document_date\": \"YYYY-MM-DD or empty\"}. "
          "Copy values exactly as written; leave a field empty if it is not on the page. Do not guess.")
def img(r):
    p = f"{H}/routed/pages/{r['sha256']}_0000.png"
    if os.path.exists(p): pm = fitz.Pixmap(p)
    else:
        data = bucket.blob(r["object"]).download_as_bytes()
        try:
            d = fitz.open(stream=data, filetype="pdf")
            if d.page_count == 0: return None
            pm = d[0].get_pixmap(dpi=110)
        except Exception:
            try: pm = fitz.Pixmap(data)
            except Exception: return None
    if max(pm.width, pm.height) > 1400:
        f = 1400 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * f), int(pm.height * f), None)
    if pm.alpha or pm.n > 3: pm = fitz.Pixmap(fitz.csRGB, pm)
    return pm.tobytes("jpeg", jpg_quality=80)
def one(r):
    try:
        b = img(r)
        if not b: return {"sha256": r["sha256"], "src": r["src"], "error": "no page"}
        for a in range(3):
            try:
                resp = cli.models.generate_content(model="gemini-3.5-flash", contents=[types.Part.from_bytes(data=b, mime_type="image/jpeg"), PROMPT],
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
