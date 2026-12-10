"""Discharge-summary completeness (V's ruling 9 Dec: every discharge summary must contain advice on discharge).
For every scanned file with DISCHARGE_SUMMARY pages (v4 labels), render those pages from the Drive mirror and ask Gemini flash
whether each page carries discharge advice. Output per file: pages, advice pages. Writes ~/mrd/v4/dsum/pages.jsonl (resumes)."""
import json, os, re, time, collections, sys
from concurrent.futures import ThreadPoolExecutor, as_completed
import fitz
from google.cloud import storage
from google import genai
from google.genai import types
H = os.path.expanduser("~/mrd/v4")
lab = [json.loads(l) for l in open(f"{H}/final_labels_v4.jsonl")]
want = collections.defaultdict(list)
for r in lab:
    if r["form_code"] == "DISCHARGE_SUMMARY": want[r["sha256"]].append(r["page"])
out = f"{H}/dsum/pages.jsonl"
done = {json.loads(l)["id"] for l in open(out) if '"error"' not in l} if os.path.exists(out) else set()
gcs = storage.Client(project="clinical-infra").bucket("clinical-infra-mrd-drive-mirror")
c = genai.Client(vertexai=True, project="clinical-infra", location="asia-south1", http_options=types.HttpOptions(timeout=90_000))
PROMPT = ("This is one page of a hospital discharge summary (India). Does THIS page contain advice on discharge: instructions to the patient "
          "such as discharge medications with doses, diet, activity, wound care, follow-up visit, warning signs or when to return? "
          'Reply with only JSON: {"has_advice": true|false, "is_discharge_summary": true|false}')
def job(sha):
    pages = sorted(want[sha]); res = []
    todo = [p for p in pages if f"{sha[:16]}_p{p}" not in done]
    if not todo: return res
    try:
        doc = fitz.open(stream=gcs.blob(f"objects/{sha}.pdf").download_as_bytes(checksum=None), filetype="pdf")
    except Exception as e: return [{"id": f"{sha[:16]}_p{p}", "error": "fetch " + str(e)[:60]} for p in todo]
    for p in todo:
        i = f"{sha[:16]}_p{p}"
        try:
            pm = doc[p - 1].get_pixmap(matrix=fitz.Matrix(100/72, 100/72))
            if max(pm.width, pm.height) > 1400:
                f = 1400 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width*f), int(pm.height*f), None)
            b = pm.tobytes("jpeg", jpg_quality=80)
        except Exception as e: res.append({"id": i, "error": "render " + str(e)[:60]}); continue
        for k in range(3):
            try:
                t = c.models.generate_content(model="gemini-3.5-flash", contents=[types.Part.from_bytes(data=b, mime_type="image/jpeg"), PROMPT],
                                              config=types.GenerateContentConfig(temperature=0)).text
                j = json.loads(re.search(r"\{.*\}", t, re.S).group(0))
                res.append({"id": i, "sha256": sha, "page": p, "has_advice": bool(j.get("has_advice")), "is_ds": bool(j.get("is_discharge_summary"))}); break
            except Exception as e: err = str(e)[:80]; time.sleep(3*(k+1))
        else: res.append({"id": i, "error": err})
    return res
print("files", len(want), "pages", sum(len(v) for v in want.values()), "done", len(done), flush=True)
with ThreadPoolExecutor(12) as ex, open(out, "a") as f:
    for n, fu in enumerate(as_completed([ex.submit(job, s) for s in want]), 1):
        for r in fu.result(): f.write(json.dumps(r) + "\n")
        f.flush()
        if n % 100 == 0: print("files", n, flush=True)
print("DONE", flush=True)
