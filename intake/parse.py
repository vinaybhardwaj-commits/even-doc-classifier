"""Tolerant parsing of model replies, and identifier normalisation."""
import json, re

UHID_RE = re.compile(r"^(UHID-\d{2,6}|AH\d{4}/\d{6})$")   # real EHRC/KX shapes; bare digit runs are rejected
_UHID_A = re.compile(r"\bUHID\b[\s:.#-]*(?:(?:NO|NUMBER)\b[\s:.#-]*)?(\d{2,6})\b", re.I)
_UHID_B = re.compile(r"\bAH\s*(\d{4})\s*/\s*(\d{6})\b", re.I)
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def parse_json_reply(text):
    """Find the first JSON object in a reply that may carry chatter or code fences. Returns dict or None."""
    if not text:
        return None
    t = re.sub(r"```(?:json)?", "", text)
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", t):
        try:
            obj, _ = dec.raw_decode(t[m.start():])
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def clean_uhid(v):
    t = str(v or "")
    m = _UHID_A.search(t)
    out = f"UHID-{m.group(1)}" if m else None
    if not out:
        m = _UHID_B.search(t)
        out = f"AH{m.group(1)}/{m.group(2)}" if m else None
    return out if out and UHID_RE.match(out) else None


def clean_date(v):
    s = str(v or "").strip()
    m = _DATE.match(s)
    if m and 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(3)) <= 31:
        return s
    m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$", s)   # dd/mm/yyyy as printed in India
    if m and 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(1)) <= 31:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return None


def clean_ip(v):
    s = re.sub(r"[^A-Za-z0-9/-]", "", str(v or ""))
    return s[:24] or None


def parse_extract(text):
    o = parse_json_reply(text) or {}
    blank = o.get("is_blank")
    return {"uhid": clean_uhid(o.get("uhid")), "ip_number": clean_ip(o.get("ip_number")),
            "admission_date": clean_date(o.get("admission_date")), "discharge_date": clean_date(o.get("discharge_date")),
            "printed_title": str(o.get("printed_title") or "").strip()[:200],
            "is_blank": blank is True or str(blank).lower() == "true", "parsed": bool(o)}


def parse_classify(text, codes):
    o = parse_json_reply(text) or {}
    code = str(o.get("form_code") or "").strip()
    return {"form_code": code if code in codes else None, "printed_title": str(o.get("printed_title") or "").strip()[:200]}
