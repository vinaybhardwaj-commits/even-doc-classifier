"""READ stage: full-page transcription (markdown, table rows kept) plus the cheap handwriting/Kannada flag detector."""
import json, re
from classifier.ocr.engines import TRANSCRIBE_PROMPT  # the exact prompt the bake-off measured; constant => byte-identical Bedrock prefix

FLAG_PROMPT = ('Look at this scanned hospital page. Reply with ONLY JSON: {"handwritten": true|false, "kannada": true|false}. '
               "handwritten is true when the main content of the page is handwritten (not just a signature or a few filled-in blanks). "
               "kannada is true when the page contains Kannada script.")


def parse_flags(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        j = json.loads(m.group(0))
    except Exception:
        return None
    if not isinstance(j, dict) or not isinstance(j.get("handwritten"), bool) or not isinstance(j.get("kannada"), bool):
        return None
    return j


def detect_flags(flash, jpeg):
    """Gemini Flash yes/no. Returns (flags dict or None, cost_usd). A failed detection is 'unknown' (-> Sonnet), never a guess."""
    from .engines import CallFailed
    try:
        r = flash.invoke(FLAG_PROMPT, [jpeg], validate=lambda t: parse_flags(t) is not None)
    except CallFailed as e:
        return None, e.cost_usd
    return parse_flags(r.text), r.cost_usd


def read_confidence(text):
    """Heuristic: 0 if empty, else 1 - share of words that are [illegible]. Not a calibrated probability."""
    words = (text or "").split()
    if not words:
        return 0.0
    ill = (text or "").lower().count("[illegible]")
    return round(max(0.0, 1.0 - ill / len(words)), 3)


def read_page(engine, jpeg):
    r = engine.invoke(TRANSCRIBE_PROMPT, [jpeg])
    return r, read_confidence(r.text)
