"""Classifier v3 page readers. One page image in, one catalogue form_code out.
Backends: gemini (Vertex asia-south1), sonnet and qwen (AWS Bedrock, profile 'bedrock').
Input: a directory of page PNGs named <page_id>.png. Output: JSONL appended, resumable."""
import json, os, sys, csv, time, argparse
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
CAT = os.path.join(HERE, "..", "taxonomy", "form_catalogue.csv")
MODELS = {"gemini": "gemini-3.5-flash", "sonnet": "global.anthropic.claude-sonnet-5-5", "qwen": "qwen.qwen3-vl-235b-a22b"}
REGION = {"sonnet": "ap-south-1", "qwen": "ap-south-1"}

L1CSV = os.path.join(HERE, "..", "taxonomy", "even_document_lexicon_l1.csv")

def l1_prompt():
    rows = list(csv.DictReader(open(L1CSV)))
    lines = [f"{r['l1_class']}: {r['name']}. {r['description']}" for r in rows if r["l1_class"] != "TC_DOCS"]
    codes = {r["l1_class"] for r in rows if r["l1_class"] != "TC_DOCS"}
    text = ("You classify one document image that a patient, doctor or Even Healthcare staff member uploaded (India). "
            "Pick the ONE class that best describes it. Use MULTIPLE only when the image clearly holds several different documents, "
            "BLANK for an empty or unreadable page, OTHER when nothing fits.\nClasses:\n" + "\n".join(lines) +
            '\nAnswer with JSON only: {"form_code": "<class>", "printed_title": "<document title as printed, or empty>"}. Never output patient names, numbers or identifiers.')
    return text, codes

def catalogue_prompt(vocab="forms"):
    if vocab == "l1": return l1_prompt()
    rows = [r for r in csv.DictReader(open(CAT)) if r["form_code"] != "NOT_A_FORM_TITLE"]
    lines = []
    for r in rows:
        cue = f" Untitled look: {r['untitled_cues']}" if r.get("untitled_cues") else ""
        lines.append(f"{r['form_code']}: {r['form_name']} [{r['family']}].{cue}")
    codes = [r["form_code"] for r in rows]
    text = ("You classify single scanned pages from the inpatient paper records of an Indian hospital (Even Hospital, Bengaluru). "
            "Pick the ONE form code that best describes this page. Use the printed form title when present; otherwise layout and content. "
            "Use BLANK_OR_STRUCK_THROUGH for an unfilled or struck-through form page, SEPARATOR_OR_NON_RECORD for scanner separators or non-records.\n"
            "Form catalogue:\n" + "\n".join(lines) +
            '\nAnswer with JSON only: {"form_code": "<code>", "printed_title": "<form title as printed, or empty>"}. Never output patient names, numbers or identifiers.')
    return text, set(codes)

def make_caller(backend, vocab="forms"):
    prompt, codes = catalogue_prompt(vocab)
    if backend == "gemini":
        from google import genai
        from google.genai import types
        c = genai.Client(vertexai=True, project="clinical-infra", location="asia-south1", http_options=types.HttpOptions(timeout=90_000))
        def call(png, fmt="png"):
            r = c.models.generate_content(model=MODELS["gemini"], contents=[types.Part.from_bytes(data=png, mime_type=f"image/{fmt}"), prompt],
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0))
            return r.text
    else:
        import boto3
        try: from classifier.aws_federation import session as _bsess
        except ImportError: from aws_federation import session as _bsess
        rt = _bsess(profile_name="bedrock").client("bedrock-runtime", region_name=REGION[backend])
        system = [{"text": prompt}] + ([{"cachePoint": {"type": "default"}}] if backend == "sonnet" else [])
        def call(png, fmt="png"):
            r = rt.converse(modelId=MODELS[backend], system=system,
                            messages=[{"role": "user", "content": [{"image": {"format": fmt, "source": {"bytes": png}}}, {"text": "Classify this page. Reply with only the JSON object, no other words."}]}],
                            inferenceConfig=({"maxTokens": 500} if backend == "sonnet" else {"maxTokens": 300, "temperature": 0}))
            return next(b["text"] for b in r["output"]["message"]["content"] if "text" in b)
    return call, codes

def shrink(png, max_side=1400, max_bytes=1_500_000):
    """Large A2/ICU sheets exceed some models' request limits: scale down so the long side is <= max_side."""
    import fitz
    pix = fitz.Pixmap(png)
    if max(pix.width, pix.height) <= max_side and len(png) <= max_bytes: return png
    f = max_side / max(pix.width, pix.height)
    return fitz.Pixmap(pix, int(pix.width * f), int(pix.height * f), None).tobytes("png")

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("backend", choices=list(MODELS)); ap.add_argument("pngdir"); ap.add_argument("out")
    ap.add_argument("--workers", type=int, default=6); ap.add_argument("--vocab", default="forms", choices=["forms", "l1"]); a = ap.parse_args()
    call, codes = make_caller(a.backend, a.vocab)
    done = {json.loads(l)["id"] for l in open(a.out) if "error" not in l} if os.path.exists(a.out) else set()
    files = {os.path.splitext(f)[0]: f for f in os.listdir(a.pngdir) if f.endswith((".png", ".jpg"))}
    ids = sorted(i for i in files if i not in done)
    print(f"{a.backend}: {len(ids)} to do, {len(done)} done", flush=True)
    def one(pid):
        fn = files[pid]; raw = open(os.path.join(a.pngdir, fn), "rb").read()
        if not raw: return {"id": pid, "backend": a.backend, "error": "empty file (render failed)"}
        fmt = "jpeg" if fn.endswith(".jpg") else "png"
        png = raw if fmt == "jpeg" else shrink(raw)
        for k in range(4):
            try:
                t = call(png, fmt); t = t[t.find("{"): t.rfind("}") + 1]; j = json.loads(t)
                code = j.get("form_code", "")
                return {"id": pid, "backend": a.backend, "form_code": code if code in codes else "INVALID:" + code[:40], "printed_title": j.get("printed_title", "")[:120]}
            except Exception as e:
                err = str(e)[:160]; time.sleep(4 * (k + 1))
        return {"id": pid, "backend": a.backend, "error": err}
    from concurrent.futures import as_completed
    with ThreadPoolExecutor(a.workers) as ex, open(a.out, "a") as f:
        for i, fu in enumerate(as_completed([ex.submit(one, x) for x in ids]), 1):
            r = fu.result()
            f.write(json.dumps(r) + "\n"); f.flush()
            if i % 100 == 0: print(f"{a.backend} {i}/{len(ids)}", flush=True)
    print("DONE", a.backend, flush=True)

if __name__ == "__main__": main()
