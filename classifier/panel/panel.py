"""Blank-page vision panel: many model families judge the same 200 answer-key pages. Writes one JSONL per model."""
import sys, os, json, glob, time, re
from concurrent.futures import ThreadPoolExecutor, as_completed
import fitz
H = os.path.dirname(os.path.abspath(__file__)); D = os.path.join(H, "..", "data", "pages")
PROMPT = ("You look at one scanned page from an Indian hospital inpatient file. Decide two things.\n"
 "blank: true when the page carries a printed form or template but nothing has been filled in (no handwriting, no entered values, no signatures, no stickers), "
 "or the page is empty, a separator sheet or a scanner target. A form with even a few handwritten entries is NOT blank.\n"
 "struck_through: true when the filled content is cancelled by large crossing lines, a big X, or 'cancelled'/'not applicable' written across it.\n"
 'Reply with only this JSON, no other words: {"blank": true|false, "struck_through": true|false}')
BEDROCK = {"haiku":"global.anthropic.claude-haiku-5-5","sonnet":"global.anthropic.claude-sonnet-5-5","opus":"global.anthropic.claude-opus-5-5",
 "qwen3vl":"qwen.qwen3-vl-235b-a22b","novapro":"apac.amazon.nova-pro-v1:0","kimi":"moonshotai.kimi-k2.5","gemma3":"google.gemma-3-27b-it","mistral3":"mistral.mistral-large-3-675b-instruct"}
VERTEX = {"gflash":"gemini-3.5-flash","glite":"gemini-3.5-flash-lite"}
def img(pdf):
    p = fitz.open(pdf)[0]; z = min(1.0, 1400 / max(p.rect.width, p.rect.height) * 72 / 72)
    pm = p.get_pixmap(matrix=fitz.Matrix(100/72, 100/72))
    if max(pm.width, pm.height) > 1400:
        f = 1400 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width*f), int(pm.height*f), None)
    return pm.tobytes("jpeg", jpg_quality=80)
def parse(t):
    m = re.search(r"\{.*\}", t or "", re.S)
    if not m: raise ValueError("no json: " + (t or "")[:60])
    j = json.loads(m.group(0)); return bool(j.get("blank")), bool(j.get("struck_through"))
def caller(name):
    if name in VERTEX:
        from google import genai; from google.genai import types
        c = genai.Client(vertexai=True, project="clinical-infra", location="asia-south1", http_options=types.HttpOptions(timeout=90_000))
        def call(b):
            r = c.models.generate_content(model=VERTEX[name], contents=[types.Part.from_bytes(data=b, mime_type="image/jpeg"), PROMPT],
                config=types.GenerateContentConfig(temperature=0)); return r.text
        return call
    import boto3
    try: from classifier.aws_federation import session as _bsess
    except ImportError: from aws_federation import session as _bsess
    rt = _bsess(profile_name="bedrock").client("bedrock-runtime", region_name="ap-south-1")
    anth = "anthropic" in BEDROCK[name]
    system = [{"text": PROMPT}] + ([{"cachePoint": {"type": "default"}}] if anth else [])
    cfg = {"maxTokens": int(os.environ.get("PANEL_MAXTOK", "600" if name in ("opus", "sonnet", "haiku") else "400" if name in ("kimi",) else "120"))}  # 120 truncated Opus JSON on 10 Dec (1,876 no-json rows)
    if not anth: cfg["temperature"] = 0
    def call(b):
        r = rt.converse(modelId=BEDROCK[name], system=system, messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": b}}}, {"text": "Judge this page. JSON only."}]}], inferenceConfig=cfg)
        return next((x["text"] for x in r["output"]["message"]["content"] if "text" in x), "")
    return call
def run(name, workers=6):
    out = os.path.join(H, f"{name}.jsonl")
    done = {json.loads(l)["id"] for l in open(out) if '"error"' not in l} if os.path.exists(out) else set()
    call = caller(name); pages = [p for p in sorted(glob.glob(D + "/*.pdf")) if os.path.basename(p)[:-4] not in done]
    def one(p):
        i = os.path.basename(p)[:-4]; b = img(p)
        for k in range(3):
            try:
                bl, st = parse(call(b)); return {"id": i, "blank": bl, "struck": st}
            except Exception as e: err = str(e)[:120]; time.sleep(3 * (k + 1))
        return {"id": i, "error": err}
    with ThreadPoolExecutor(workers) as ex, open(out, "a") as f:
        for fu in as_completed([ex.submit(one, p) for p in pages]): f.write(json.dumps(fu.result()) + "\n"); f.flush()
    print("DONE", name, flush=True)
if __name__ == "__main__":
    for n in sys.argv[1:]: run(n)
