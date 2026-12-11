"""QC gate for the cheap first reader (Gemini 3.5 Flash). A page's answer is accepted only if every check passes; otherwise the page goes to Sonnet.
Page checks (transcription + page fields): length vs ink density, repetition loops, row structure, number/unit sanity, identity agrees with the page text.
Document check (after merging pages): required class fields present.  All thresholds are module constants, calibrated on the 200-page bench (see REPORT)."""
import re
from . import schemas
from .extract import identity_disagrees

LEN_MIN, LEN_MAX = 0.45, 2.6       # alnum chars in the transcription per ink component (bench: Sonnet p2..p98 = 0.31..2.0)
MIN_LINES_FOR_REP, UNIQ_MIN = 8, 0.55
NUM_OK_MIN = 0.75                  # share of lab values that parse as numbers or known qualitative results
GROUNDED_MIN = 0.9                 # share of lab values whose digits literally appear in the transcription
QUALITATIVE = {"positive", "negative", "reactive", "non reactive", "nonreactive", "non-reactive", "nil", "normal", "abnormal", "absent", "present", "trace",
               "detected", "not detected", "clear", "turbid", "pale yellow", "yellow", "adequate", "seen", "not seen", "o", "a", "b", "ab", "o positive", "o negative",
               "a positive", "a negative", "b positive", "b negative", "ab positive", "ab negative", "few", "occasional", "plenty", "no growth", "sterile"}
_NUM = re.compile(r"^[<>≤≥~]?\s*[-+]?\d[\d,]*(\.\d+)?\s*(-|to)?\s*([-+]?\d[\d,]*(\.\d+)?)?\s*%?$")
_UNIT = re.compile(r"^[A-Za-zµμ%/0-9\^\.\*×\-\s\[\]\(\)]{1,24}$")


def ink_components(jpeg):
    """Count of glyph-sized ink blobs: a cheap proxy for how much text the page holds."""
    import numpy as np, cv2
    try:
        a = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE) if jpeg else None
    except cv2.error:
        a = None
    if a is None:
        return 0      # undecodable: density unknown, the length check is skipped (the other checks still run)
    b = cv2.adaptiveThreshold(a, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    _, _, st, _ = cv2.connectedComponentsWithStats(b)
    ar, h, w = st[1:, 4], st[1:, 3], st[1:, 2]
    return int(((ar >= 6) & (h < 80) & (w < 120)).sum())


TABLE_H, TABLE_V = 35, 40     # long ruled lines (horizontal, vertical) on the page: bench tables 28/30 pages, printed/outside/poor-scan/other 1/150


def is_tabular(jpeg):
    """Ruled-table page. The combined call degrades table-row transcription on these (bench CER 12-15% two-call vs 22-30% combined), so they keep the v2 two calls."""
    import numpy as np, cv2
    try:
        a = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE) if jpeg else None
    except cv2.error:
        a = None
    if a is None:
        return False
    b = cv2.adaptiveThreshold(a, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    h, w = b.shape
    hk = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(w // 12, 1), 1)))
    vk = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(h // 25, 1))))
    return cv2.connectedComponents(hk)[0] - 1 >= TABLE_H and cv2.connectedComponents(vk)[0] - 1 >= TABLE_V


def alnum(s):
    return len(re.sub(r"[\W_]", "", s or ""))


def length_reason(transcript, comps):
    if comps < 40:
        return None   # nearly blank page: density is no guide; the other checks still apply
    r = alnum(transcript) / comps
    return "len_low" if r < LEN_MIN else ("len_high" if r > LEN_MAX else None)


def repetition_reason(transcript):
    ls = [re.sub(r"\s+", " ", l.strip().lower()) for l in (transcript or "").splitlines() if len(re.sub(r"[\W_]", "", l)) >= 4]
    if len(ls) >= MIN_LINES_FOR_REP and len(set(ls)) / len(ls) < UNIQ_MIN:
        return "repetition"
    return None


def _value_ok(v):
    v = (v or "").strip().lower()
    return bool(v) and (bool(_NUM.match(v)) or v in QUALITATIVE)


def numbers_reasons(norm, transcript):
    tests = norm["fields"].get("tests") or []
    if not tests:
        return []
    out = []
    vals = [t["param_value"] for t in tests]
    if sum(_value_ok(v) for v in vals) / len(vals) < NUM_OK_MIN:
        out.append("numbers_unparsed")
    if any(t["unit"] and not _UNIT.match(t["unit"]) for t in tests):
        out.append("units_unparsed")
    hay = re.sub(r"[^0-9a-z.]", "", (transcript or "").lower())
    dig = [re.sub(r"[^0-9a-z.]", "", (v or "").lower()) for v in vals if re.search(r"\d", v or "")]
    if dig and sum(d in hay for d in dig) / len(dig) < GROUNDED_MIN:
        out.append("numbers_not_in_transcription")
    return out


def page_reasons(cls, jpeg, transcript, norm, comps=None):
    """-> list of failure reasons for one page; [] means the cheap answer is accepted."""
    rs = []
    if not (transcript or "").strip():
        return ["empty"]
    c = ink_components(jpeg) if comps is None else comps
    for x in (length_reason(transcript, c), repetition_reason(transcript)):
        if x:
            rs.append(x)
    rs += numbers_reasons(norm, transcript)
    if identity_disagrees(norm["identity"], transcript):
        rs.append("identity_disagrees")
    return rs


def doc_reasons(cls, norm):
    return [f"missing:{m}" for m in schemas.missing_required(cls, norm)]
