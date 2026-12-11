"""Pure metric functions (no I/O)."""
import re, json
from rapidfuzz.distance import Levenshtein
from rapidfuzz import fuzz

def norm(t): return re.sub(r"\s+", " ", (t or "").lower()).strip()
def cer(hyp, ref):
    r = norm(ref); h = norm(hyp)
    return Levenshtein.distance(h, r) / max(1, len(r))
def wer(hyp, ref):
    r = norm(ref).split(); h = norm(hyp).split()
    return Levenshtein.distance(h, r) / max(1, len(r))
KN = re.compile(r"[ಀ-೿]")
def kannada_only(t): return "".join(KN.findall(t or ""))
def kannada_cer(hyp, ref):
    """None when the reference has no Kannada characters."""
    r = kannada_only(ref)
    return None if not r else Levenshtein.distance(kannada_only(hyp), r) / len(r)
def digits(s): return re.sub(r"\D", "", s or "")
def field_hits(ref_fields, text):
    """Fraction of reference fields (uhid, ip_number, dates, drug_names) found in text. Returns (hit, total)."""
    t = norm(text); td = digits(text); hit = tot = 0
    def has_id(v):
        d = digits(v); return bool(d) and d in td
    def has_date(v):
        d = re.findall(r"\d+", v or "")
        if len(d) < 3: return norm(v) in t
        dd, mm, yy = d[0].zfill(2), d[1].zfill(2), d[2][-2:]
        return bool(re.search(rf"0?{int(dd)}\D{{1,3}}0?{int(mm)}\D{{1,3}}(?:20)?{yy}\b", t))
    def has_drug(v):
        v = norm(v); return bool(v) and (v in t or fuzz.partial_ratio(v, t) >= 88)
    for key, fn in (("uhid", has_id), ("ip_number", has_id)):
        v = ref_fields.get(key)
        if v: tot += 1; hit += fn(str(v))
    for v in ref_fields.get("dates") or []: tot += 1; hit += has_date(str(v))
    for v in ref_fields.get("drug_names") or []: tot += 1; hit += has_drug(str(v))
    return hit, tot
def rows(text): return [l for l in (text or "").splitlines() if l.count("|") >= 1 and len(norm(l)) > 3]
def row_preservation(hyp, ref):
    """Fraction of reference table rows (lines with ' | ') recovered as one hypothesis line (fuzzy ratio >= 80). None if no ref rows."""
    rr = rows(ref)
    if not rr: return None
    hl = [norm(re.sub(r"[|]", " ", l)) for l in (hyp or "").splitlines() if l.strip()]
    ok = sum(any(fuzz.ratio(norm(re.sub(r"[|]", " ", r)), h) >= 80 for h in hl) for r in rr)
    return ok / len(rr)
def parse_json(t):
    m = re.search(r"\{.*\}", t or "", re.S)
    try: return json.loads(m.group(0)) if m else None
    except Exception: return None
