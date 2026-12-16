"""Shared paths, label mapping and LLM adapters for the Docs API / docclassify benchmark.
PHI (pages, text, outputs) stays under WORK (outside the repo). Only Bedrock (ap-south-1 / global profiles) and Vertex (clinical-infra) receive page content."""
import os, io, json, csv, time, re, threading
from PIL import Image
HOME = os.path.expanduser("~")
PAGES = f"{HOME}/rcr/routed/pages"
LABELS = f"{HOME}/rcr/final_labels.jsonl"
KEY = f"{HOME}/rcr/key_opus.jsonl"
WORK = f"{HOME}/rcr/bench"
SRC = f"{HOME}/docsapi_src"            # read-only copy of the Even monorepo subset (commit fac9807c59); never copied into git
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
L2MAP = os.path.join(REPO, "taxonomy", "even_document_lexicon_l2_ehrc_paper.csv")
MAXSIDE = 1600

# Even's class -> our L1. None = no L1 equivalent (flagged in the report).
EVEN2L1 = {
    "BIRTH_CERTIFICATE": "CERTIFICATE", "IMMUN_CERTIFICATE": "CERTIFICATE", "LAB_REPORT": "LAB_REPORT",
    "PRESCRIPTION": "PRESCRIPTION", "INVOICE": "INVOICE", "DISCHARGE_SUMMARY": "DISCHARGE_SUMMARY",
    "RADIOLOGY_REPORT": "RADIOLOGY_REPORT", "INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES": "CLINICAL_NOTES",
    "DIAGNOSTIC_REPORT": "DIAGNOSTIC_REPORT", "OTHER": "OTHER",
}
EVEN_CLASSES_PICKLE = ["BIRTH_CERTIFICATE","IMMUN_CERTIFICATE","LAB_REPORT","PRESCRIPTION","INVOICE","DISCHARGE_SUMMARY","RADIOLOGY_REPORT","INPATIENT_CASE_PAPER_OR_PROGRESS_NOTES","DIAGNOSTIC_REPORT"]

def read_jsonl(p): return [json.loads(l) for l in open(p)] if os.path.exists(p) else []
def form2l1(): return {r["form_code"]: r["l1_class"] for r in csv.DictReader(open(L2MAP))}
def final_labels(): return {r["id"]: r["form_code"] for r in read_jsonl(LABELS)}
def blind_key(): return {r["id"]: r["form_code"] for r in read_jsonl(KEY) if "form_code" in r}
def sample(): return json.load(open(f"{WORK}/sample.json"))   # {id: {"form":..., "l1":..., "truth_src": "blind_key"|"final"}}

def page_png(pid): return open(f"{PAGES}/{pid}.png", "rb").read()
def page_jpeg(pid, maxside=MAXSIDE, q=85):
    im = Image.open(f"{PAGES}/{pid}.png").convert("RGB"); s = maxside / max(im.size)
    if s < 1: im = im.resize((int(im.width*s), int(im.height*s)), Image.LANCZOS)
    b = io.BytesIO(); im.save(b, "JPEG", quality=q); return b.getvalue()

# ---- cached stage output: one json per page id under WORK/<stage>/ ----
def cache_path(stage, pid): d = f"{WORK}/{stage}"; os.makedirs(d, exist_ok=True); return f"{d}/{pid}.json"
def cached(stage, pid, fn):
    p = cache_path(stage, pid)
    if os.path.exists(p):
        try: return json.load(open(p))
        except Exception: pass
    r = fn(); json.dump(r, open(p, "w")); return r
def load_stage(stage): 
    d = f"{WORK}/{stage}"; return {f[:-5]: json.load(open(f"{d}/{f}")) for f in os.listdir(d)} if os.path.isdir(d) else {}

# ---- LLM adapters. Each returns dict(text, in_tok, out_tok, latency_s) ----
BEDROCK_IDS = {"opus": "global.anthropic.claude-opus-5-5", "sonnet": "global.anthropic.claude-sonnet-5-5"}
VERTEX_IDS = {"gflash": "gemini-3.5-flash"}
# ASSUMED list prices, USD per 1M tokens (in, out). Unverified: replace with the billing sheet before quoting cost.
PRICE = {"gflash": (0.30, 2.50), "opus": (5.0, 25.0), "sonnet": (3.0, 15.0)}
DOCAI_PER_PAGE = 1.5 / 1000   # list price OCR, unverified (same assumption as the ocr-bakeoff lane)
def cost(model, i, o): a, b = PRICE[model]; return (i*a + o*b) / 1e6

_tl = threading.local()
def _bedrock():
    if not hasattr(_tl, "b"):
        import boto3
        try: from classifier.aws_federation import session as _bsess
        except ImportError: from aws_federation import session as _bsess
        _tl.b = _bsess(profile_name="bedrock").client("bedrock-runtime", region_name="ap-south-1")
    return _tl.b
_gc = None
def _gem():
    global _gc
    if _gc is None:
        from google import genai; _gc = genai.Client(vertexai=True, project="clinical-infra", location="asia-south1")
    return _gc

def llm(model, system, user_text="", jpeg=None, max_tokens=4000, json_schema=None, retries=4):
    """model in gflash|opus|sonnet. System holds the fixed instructions (cachePoint last for Anthropic); no temperature for Anthropic."""
    err = None
    for k in range(retries):
        t0 = time.time()
        try:
            if model in VERTEX_IDS:
                from google.genai import types
                parts = ([types.Part.from_bytes(data=jpeg, mime_type="image/jpeg")] if jpeg else []) + [user_text or "Process this page."]
                cfg = dict(temperature=0, system_instruction=system, max_output_tokens=max_tokens, thinking_config=types.ThinkingConfig(thinking_budget=0))
                if json_schema is not None: cfg.update(response_mime_type="application/json", response_schema=json_schema)
                r = _gem().models.generate_content(model=VERTEX_IDS[model], contents=parts, config=types.GenerateContentConfig(**cfg))
                u = r.usage_metadata
                return dict(text=r.text or "", in_tok=getattr(u, "prompt_token_count", 0) or 0,
                            out_tok=(getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0), latency_s=time.time()-t0)
            content = ([{"image": {"format": "jpeg", "source": {"bytes": jpeg}}}] if jpeg else []) + [{"text": user_text or "Process this page."}]
            r = _bedrock().converse(modelId=BEDROCK_IDS[model], system=[{"text": system}, {"cachePoint": {"type": "default"}}],
                                    inferenceConfig={"maxTokens": max_tokens}, messages=[{"role": "user", "content": content}])
            u = r.get("usage", {})
            return dict(text="".join(x.get("text", "") for x in r["output"]["message"]["content"]), in_tok=u.get("inputTokens", 0),
                        out_tok=u.get("outputTokens", 0), latency_s=time.time()-t0)
        except Exception as e:
            err = e; time.sleep(2 ** k)
    return dict(text="", in_tok=0, out_tok=0, latency_s=0, error=str(err)[:300])

def parse_json(t):
    t = (t or "").strip()
    m = re.search(r"\{.*\}", t, re.S)
    try: return json.loads(m.group(0)) if m else None
    except Exception: return None
