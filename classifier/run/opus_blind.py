"""Opus 5.5 blind page classification (the C10 blind prompt, docs/medgemma/C10-BLIND-PROMPT.md): the fallback for pages C10 is unsure of. The request is a pure function of the page image
(same template as medgemma/cycle/c10_blind.py, catalogue = taxonomy/form_catalogue.csv). No Sonnet, no pipeline labels."""
import csv, json, os, re, concurrent.futures as cf
MODEL = "global.anthropic.claude-opus-5-5"
CAT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "taxonomy", "form_catalogue.csv")
INSTR = ("You classify ONE scanned page from an Indian hospital inpatient file. Look only at the page image. Choose the single form_code from the catalogue below that this page is. "
         "Many pages carry no printed title: use the layout, the table or field structure, the handwriting or printout style and the content, with the 'cues' column. "
         "Use UNSURE only if no catalogue code fits with reasonable confidence. blank is true only when the page has no filled-in content (an empty printed form, a blank sheet, a separator, a struck-through page).\n"
         'Reply with ONE JSON object and nothing else: {"form_code": "<CODE or UNSURE>", "blank": true|false, "title_text": "<printed title as written, or null>"}\n\nCATALOGUE (code | name | cues for untitled pages | printed title variants):\n')
USER_TEXT = "Classify this page. Reply with the JSON object only."


def system_text(cat_csv=CAT):
    L = []
    for r in csv.DictReader(open(cat_csv)):
        v = [x.strip()[:40] for x in (r.get("title_variants") or "").split("|") if x.strip()][:1]
        L.append(f"{r['form_code']} | {r['form_name']} | {(r.get('untitled_cues') or '').strip()[:140]} | {'; '.join(v)}")
    return INSTR + "\n".join(L)


def build_request(image_bytes, sys_text):
    return dict(modelId=MODEL, system=[{"text": sys_text}, {"cachePoint": {"type": "default"}}],
                messages=[{"role": "user", "content": [{"image": {"format": "jpeg", "source": {"bytes": image_bytes}}}, {"text": USER_TEXT}]}], inferenceConfig={"maxTokens": 1000})


class OpusBlind:
    """classify([(id, jpeg)]) -> {id: {"form_code", "blank", "title_text"} | {"error": type}}. client = a bedrock-runtime client (default: profile $C10_OPUS_PROFILE or "bedrock", us-west-2).
    before_call() is called before every paid call (the run ledger gate: raises past the cap, the page then gets {"error": "Capped"})."""
    def __init__(self, client=None, before_call=None, workers=8, sys_text=None):
        self._client, self.before, self.workers, self.sys, self.calls = client, before_call, workers, sys_text or system_text(), 0
    def client(self):
        if self._client is None:
            from botocore.config import Config
            from classifier import aws_federation as AF      # profile mode: boto3.Session(profile); oidc mode (Cloud Run): the keyless GCP->AWS federation (no keys in the image)
            region = os.environ.get("C10_OPUS_REGION") or ("ap-south-1" if AF.mode() == "oidc" else "us-west-2")
            self._client = AF.session(profile_name=os.environ.get("C10_OPUS_PROFILE", "bedrock"), region_name=region).client("bedrock-runtime", config=Config(read_timeout=120, retries=dict(max_attempts=4, mode="adaptive")))
        return self._client
    def _one(self, item):
        i, jpg = item
        try:
            if self.before: self.before()
            self.calls += 1
            r = self.client().converse(**build_request(jpg, self.sys)); txt = "".join(b.get("text", "") for b in r["output"]["message"]["content"])
            m = re.search(r"\{.*\}", txt, re.S); j = json.loads(m.group(0)) if m else None
            if not isinstance(j, dict) or not j.get("form_code"): return i, {"error": "unparsed"}
            return i, {"form_code": j["form_code"], "blank": j.get("blank"), "title_text": j.get("title_text")}
        except Exception as e: return i, {"error": type(e).__name__}
    def classify(self, items):
        with cf.ThreadPoolExecutor(self.workers) as ex: return dict(ex.map(self._one, items))
