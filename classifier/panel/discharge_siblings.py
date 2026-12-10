"""Confirm 'discharge summary without advice': read EVERY page of each flagged file for discharge advice (Gemini flash). Resumes."""
import json, os, re, time
from concurrent.futures import ThreadPoolExecutor, as_completed
import fitz
from google.cloud import storage
from google import genai
from google.genai import types
H = os.path.expanduser("~/mrd/v4")
import collections
pairs = json.load(open(f"{H}/dsum2/sibling_pages.json")); want = collections.defaultdict(list)
for s, p in pairs: want[s].append(p)
shas = list(want)
out = f"{H}/dsum2/sibling.jsonl"
done = {json.loads(l)["id"] for l in open(out) if '"error"' not in l} if os.path.exists(out) else set()
gcs = storage.Client(project="clinical-infra").bucket("clinical-infra-mrd-drive-mirror")
c = genai.Client(vertexai=True, project="clinical-infra", location="asia-south1", http_options=types.HttpOptions(timeout=90_000))
PROMPT = ("One page from a hospital inpatient file (India). Does THIS page contain advice on discharge: instructions to the patient at discharge "
          "such as discharge medications with doses, diet, activity, wound care, follow-up visit, warning signs or when to return? "
          'Reply with only JSON: {"has_advice": true|false}')
def job(sha):
    res = []
    try: doc = fitz.open(stream=gcs.blob(f"objects/{sha}.pdf").download_as_bytes(checksum=None), filetype="pdf")
    except Exception as e: return [{"id": sha[:16], "sha256": sha, "error": "fetch " + str(e)[:60]}]
    for p in sorted(want[sha]):
        i = f"{sha[:16]}_p{p}"
        if i in done: continue
        pm = doc[p - 1].get_pixmap(matrix=fitz.Matrix(100/72, 100/72))
        if max(pm.width, pm.height) > 1400:
            f = 1400 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width*f), int(pm.height*f), None)
        b = pm.tobytes("jpeg", jpg_quality=80)
        for k in range(3):
            try:
                t = c.models.generate_content(model="gemini-3.5-flash", contents=[types.Part.from_bytes(data=b, mime_type="image/jpeg"), PROMPT],
                                              config=types.GenerateContentConfig(temperature=0)).text
                res.append({"id": i, "sha256": sha, "page": p, "has_advice": bool(json.loads(re.search(r"\{.*\}", t, re.S).group(0)).get("has_advice"))}); break
            except Exception as e: err = str(e)[:80]; time.sleep(3*(k+1))
        else: res.append({"id": i, "sha256": sha, "page": p, "error": err})
    return res
print("files", len(shas), flush=True)
with ThreadPoolExecutor(16) as ex, open(out, "a") as f:
    for n, fu in enumerate(as_completed([ex.submit(job, s) for s in shas]), 1):
        for r in fu.result(): f.write(json.dumps(r) + "\n")
        f.flush()
        if n % 25 == 0: print("files", n, flush=True)
print("DONE", flush=True)
