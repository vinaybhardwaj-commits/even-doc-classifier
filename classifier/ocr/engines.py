"""One adapter per OCR engine. Each engine: .name, .transcribe(jpeg_bytes) -> dict(text, in_tok, out_tok, latency_s).
Only Bedrock (ap-south-1 / global profiles, AWS_PROFILE bedrock) and Vertex (clinical-infra, India/Singapore) are used. Nothing else receives page images."""
import time

TRANSCRIBE_PROMPT = (
 "You are a document OCR engine for scanned hospital records (English, Kannada, Hindi; printed and handwritten). "
 "Transcribe ALL text on the page exactly as written, in natural reading order, top to bottom. Keep Kannada/Hindi in their own script (do not translate or transliterate). "
 "Tables: output one line per table row, cells separated by ' | ', in row order. Mark checkboxes as [x] or [ ]. "
 "Handwriting: transcribe as best you can; use [illegible] for unreadable words. Include stamps, headers, footers and printed form labels. "
 "Do not summarise, correct, explain or add commentary. Output only the transcription.")
FIELDS_PROMPT = (
 'Read this scanned hospital page and extract the key fields that are visibly present. Reply with only JSON: '
 '{"uhid": str|null, "ip_number": str|null, "dates": [str], "drug_names": [str]}. '
 'dates as written (dd/mm/yyyy where possible); drug_names are medicine names written on the page. Use null / [] if absent. Do not guess.')

BEDROCK_IDS = {"opus": "global.anthropic.claude-opus-5-5", "sonnet": "global.anthropic.claude-sonnet-5-5", "qwen3vl": "qwen.qwen3-vl-235b-a22b"}
VERTEX_IDS = {"gflash": "gemini-3.5-flash", "gpro": "gemini-3.5-pro"}
VERTEX_LOC = {"gflash": "asia-south1", "gpro": "global"}  # gpro: only if available in global
ENGINE_NAMES = ["gflash", "opus", "sonnet", "qwen3vl"]
# Engines checked and unavailable (reported by bench.availability): gemini-3.5-pro (404 in asia-south1/asia-southeast1), Textract (AccessDenied), Mistral OCR (not on Bedrock), Document AI (no processor).

class Engine:
    name = "base"
    raw = False  # True: engine gets the original page bytes (PNG), not the resized jpeg
    def call(self, jpeg, prompt):  # -> (text, in_tok, out_tok)
        raise NotImplementedError
    def run(self, jpeg, prompt=TRANSCRIBE_PROMPT, retries=3):
        err = None
        for k in range(retries):
            t0 = time.time()
            try:
                text, i, o = self.call(jpeg, prompt)
                return {"text": text, "in_tok": i, "out_tok": o, "latency_s": round(time.time() - t0, 2)}
            except Exception as e:
                err = str(e)[:200]; time.sleep(4 * (k + 1))
        return {"error": err}
    def transcribe(self, jpeg): return self.run(jpeg, TRANSCRIBE_PROMPT)
    def fields(self, jpeg): return self.run(jpeg, FIELDS_PROMPT)

class Bedrock(Engine):
    def __init__(self, name, max_tokens=8000, client=None):
        self.name = name; self.model = BEDROCK_IDS[name]; self.max_tokens = max_tokens
        if client is None:
            import boto3
            try: from classifier.aws_federation import session as _bsess
            except ImportError: from aws_federation import session as _bsess
            client = _bsess(profile_name="bedrock").client("bedrock-runtime", region_name="ap-south-1")
        self.rt = client
    def call(self, jpeg, prompt):
        anth = "anthropic" in self.model
        system = [{"text": prompt}] + ([{"cachePoint": {"type": "default"}}] if anth else [])  # fixed instructions in system, cachePoint last
        cfg = {"maxTokens": self.max_tokens}
        if not anth: cfg["temperature"] = 0  # no temperature for Anthropic
        r = self.rt.converse(modelId=self.model, system=system, inferenceConfig=cfg,
            messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": jpeg}}}, {"text": "Process this page."}]}])
        text = "".join(x.get("text", "") for x in r["output"]["message"]["content"])
        u = r.get("usage", {}); return text, u.get("inputTokens", 0), u.get("outputTokens", 0)

class Gemini(Engine):
    def __init__(self, name="gflash", location=None, client=None):
        self.name = name; self.model = VERTEX_IDS[name]; location = location or VERTEX_LOC[name]
        if client is None:
            from google import genai
            client = genai.Client(vertexai=True, project="clinical-infra", location=location)
        self.c = client
    def call(self, jpeg, prompt):
        from google.genai import types
        r = self.c.models.generate_content(model=self.model, contents=[types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), "Process this page."],
            config=types.GenerateContentConfig(temperature=0, system_instruction=prompt, max_output_tokens=16000))
        u = r.usage_metadata
        return r.text or "", getattr(u, "prompt_token_count", 0) or 0, (getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0)

def make(name):
    if name == "fitz": return Fitz()
    if name == "docai": return DocAI()
    if name == "even_prod": return EvenProd(DocAI())
    return Gemini(name) if name in VERTEX_IDS else Bedrock(name)

# ---- production baselines (mirror monorepo ml/docs_processing api/ocr.py extract_text(): FITZ text layer, else Document AI OCR in location us) ----
def fitz_text(data, kind="png"):
    """PyMuPDF text layer of a single page (image or PDF bytes). Scanned images have none -> ''."""
    import fitz
    d = fitz.open(stream=data, filetype=kind)
    return "\n".join(p.get_text() for p in d).strip()

class Fitz(Engine):
    """FITZ alone. Takes the original page bytes (PNG), not the resized jpeg."""
    name = "fitz"; raw = True
    def call(self, data, prompt): return fitz_text(data), 0, 0

class DocAI(Engine):
    """Google Document AI OCR (location us, allowed by orchestrator 2026-12-11). Needs env DOCAI_PROCESSOR_ID. Cost: $1.50/1000 pages list (unverified)."""
    name = "docai"; raw = True
    def __init__(self, processor_id=None, location="us", client=None):
        import os
        self.pid = processor_id or os.environ.get("DOCAI_PROCESSOR_ID"); self.loc = location; self._c = client
        if not self.pid and client is None: raise RuntimeError("DOCAI_PROCESSOR_ID not set / no processor in clinical-infra us")
    def call(self, data, prompt):
        if self._c: return self._c(data), 0, 0
        import google.auth, google.auth.transport.requests as r, requests, base64
        c, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"]); c.refresh(r.Request())
        u = f"https://{self.loc}-documentai.googleapis.com/v1/projects/clinical-infra/locations/{self.loc}/processors/{self.pid}:process"
        x = requests.post(u, headers={"Authorization": "Bearer " + c.token}, timeout=120,
                          json={"rawDocument": {"content": base64.b64encode(data).decode(), "mimeType": "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"}})
        x.raise_for_status(); return x.json()["document"].get("text", ""), 0, 0

class EvenProd(Engine):
    """EVEN_PROD baseline: FITZ text layer when present, else Document AI OCR."""
    name = "even_prod"; raw = True
    def __init__(self, docai, fitz_fn=None): self.docai = docai; self.fitz = fitz_fn or (lambda d: fitz_text(d, "png" if d[:4] == b"\x89PNG" else "jpeg"))
    def call(self, data, prompt):
        t = self.fitz(data)
        return (t, 0, 0) if t.strip() else self.docai.call(data, prompt)
