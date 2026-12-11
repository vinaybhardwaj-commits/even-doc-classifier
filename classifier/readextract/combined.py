"""v2.1 ONE CALL PER PAGE: a single prompt returns the full transcription (markdown, table rows kept), the class fields and the identity block.
Output records keep the v2 schemas (kind=read per page, kind=extract per document), so downstream code is unchanged.
The system prompt is constant per class => byte-identical Bedrock prefix, cachePoint last."""
import re
from classifier.ocr.engines import TRANSCRIBE_PROMPT
from . import schemas
from .extract import parse_obj

COMBINED_MAX_TOKENS = 12000
USER_TEXT = "Process this page."
_T = re.compile(r"<transcription>(.*?)</transcription>", re.S)
_F = re.compile(r"<fields>(.*?)</fields>", re.S)
# the bake-off-measured transcription instructions, minus its closing 'Output only the transcription.'
_TRANSCRIBE = TRANSCRIBE_PROMPT.replace(" Output only the transcription.", "")
_RULES = schemas._RULES.replace(" When several pages are given they are one document: combine them.", "")


def system_prompt(cls):
    what = cls.replace("_", " ").lower()
    return (f"You process one scanned page of an Indian hospital document (printed or handwritten); the document is a {what}. Do two things, in this order. "
            f"1) TRANSCRIPTION. {_TRANSCRIBE} Output it between <transcription> and </transcription>. "
            f"2) FIELDS. From the same page, output a JSON object between <fields> and </fields> of this shape: {schemas.shape(cls)}. {_RULES} "
            "Fill only what is on this page. Output nothing outside the two tagged blocks.")


def parse_combined(text):
    """-> (transcription, fields_obj) or None. Both blocks must be present and closed (an unclosed block means the output was cut off)."""
    t, f = _T.search(text or ""), _F.search(text or "")
    if not t or not f:
        return None
    obj = parse_obj(f.group(1))
    return (t.group(1).strip(), obj) if obj is not None else None


def run_page(engine, cls, jpeg):
    """One combined call. -> (CallResult, transcription, normalised fields). Raises CallFailed (truncated or no valid answer)."""
    r = engine.invoke(system_prompt(cls), [jpeg], USER_TEXT, validate=lambda t: parse_combined(t) is not None, max_tokens=COMBINED_MAX_TOKENS)
    text, obj = parse_combined(r.text)
    return r, text, schemas.normalize(cls, obj)
