"""Does adding OCR text to the Gemini Flash catalogue classifier prompt change form accuracy? Run with/without text; score vs final_labels and blind key."""
import os, sys, json, re
from concurrent.futures import ThreadPoolExecutor
from .common import *
from .bench import sample_ids

def build_prompt(base, text=None):
    if not text: return base
    return base + "\n\nOCR transcription of this page (machine-read, may contain errors; use it together with the image):\n<ocr>\n" + text[:6000] + "\n</ocr>"

def classify(client, types, prompt, jpeg, codes):
    r = client.models.generate_content(model="gemini-3.5-flash", contents=[types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), "Classify this page."],
        config=types.GenerateContentConfig(temperature=0, system_instruction=prompt, response_mime_type="application/json"))
    m = re.search(r"\{.*\}", r.text or "", re.S); c = json.loads(m.group(0)).get("form_code", "") if m else ""
    return c if c in codes else "INVALID"

def score(pred, lab, key):
    out = {}
    for name, ref in (("final_labels", lab), ("blind_key", key)):
        ids = [i for i in pred if i in ref]
        out[name] = {"n": len(ids), "acc": sum(pred[i] == ref[i] for i in ids) / max(1, len(ids))}
    return out

def run(engine="opus", workers=6):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    import v3_readers
    from google import genai; from google.genai import types
    base, codes = v3_readers.catalogue_prompt("forms")
    c = genai.Client(vertexai=True, project="clinical-infra", location="asia-south1")
    txt = {r["id"]: r["text"] for r in read_jsonl(os.path.join(WORK, "out", f"{engine}.text.jsonl")) if "error" not in r}
    ids = [i for i, _ in sample_ids() if i in txt]
    lab = labels(); key = {r["id"]: r["form_code"] for r in read_jsonl(KEY) if "form_code" in r}
    res = {}
    for arm in ("without", "with"):
        def one(i):
            for k in range(3):
                try: return i, classify(c, types, build_prompt(base, txt[i] if arm == "with" else None), page_jpeg(i), codes)
                except Exception: pass
            return i, "ERROR"
        with ThreadPoolExecutor(workers) as ex: pred = dict(ex.map(one, ids))
        json.dump(pred, open(os.path.join(WORK, f"cls_{arm}.json"), "w")); res[arm] = score(pred, lab, key)
    return res

if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1] if len(sys.argv) > 1 else "opus"), indent=1))
