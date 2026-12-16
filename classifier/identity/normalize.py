"""Normalisation of identity fields read off pages. Pure functions, no I/O."""
import re
from datetime import date, datetime

# ---------- UHID ----------
_UHID_PREFIX = re.compile(r"^(?:(?:UHID|UHI|UH1D|UHD)(?:NUMBER|NO)?)?[\-:#./]*", re.I)


# Altius / EHBR convention: db13 kx_uhid is AHYYYY/NNNNNN (YYYY = two consecutive Indian-FY years, e.g. 2122;
# NNNNNN = zero-padded sequence). Scans write it with any separator or none, so every such read is canonicalised.
_AH_SEP = r"[\-_/.LI|]*"                  # handwritten '/' is often read as l / I / | (input is upper-cased, so l -> L)
_AH_CANON = re.compile(r"AH" + _AH_SEP + r"(\d{2})" + _AH_SEP + r"(\d{2})" + _AH_SEP + r"(\d+)")
_AH_FY3 = re.compile(r"AH(\d{2})(\d)[\-_/.LI|]+(\d+)")      # 'AH212/123': the last FY digit dropped (AH212 -> AH2122)
# Valid KX UHID (even monorepo integrations/db/dblookups/kx_uhid.go): (?i)^(uhid-\d+|AH(2122|2223|2324|2425|2526|2627)/\d+)$
KX_AH_FY = ("2122", "2223", "2324", "2425", "2526", "2627")
KX_UHID_RE = re.compile(r"(?i)(uhid-\d+|AH(?:2122|2223|2324|2425|2526|2627)/\d+)")


def is_valid_kx_uhid(u):
    return bool(u) and KX_UHID_RE.fullmatch(str(u)) is not None


def _ah_seq(seq):
    """Sequence digits -> 6-digit pad. Excess leading zeros are stripped; a number that still needs more than 6 digits is no UHID."""
    n = int(seq)
    return f"{n:06d}" if n <= 999999 else None


def canonical_ah(body):
    """'AH...' (upper-case, spaces stripped) -> 'AHyyyy/nnnnnn', or None when it is not a well-formed, KX-valid Altius UHID
    (second FY year must be first+1 mod 100 and the FY one KX knows; sequence zero-padded to 6, excess leading zeros stripped;
    separator may be - _ / . or a misread l I |; AH212/n -> AH2122/n). O -> 0 inside the digit part only."""
    if not body.startswith("AH"):
        return None
    fixed = "AH" + body[2:].replace("O", "0")
    m = _AH_CANON.fullmatch(fixed)
    if m:
        y1, y2, seq = m.groups()
        if int(y2) != (int(y1) + 1) % 100:
            m = None
    if not m:
        m3 = _AH_FY3.fullmatch(fixed)
        if not m3:
            return None
        y1, d, seq = m3.groups()
        y2 = f"{(int(y1) + 1) % 100:02d}"
        if y2[0] != d:
            return None
    s = _ah_seq(seq)
    out = f"AH{y1}{y2}/{s}" if s else None
    return out if out and is_valid_kx_uhid(out) else None


def normalize_uhid(raw):
    """-> canonical UHID string or None.
    digits -> UHID-<digits>; UHID-n -> upper; AH<FY><seq> (Altius) -> AHyyyy/nnnnnn (see canonical_ah);
    any other AH... -> upper verbatim (spaces stripped).
    O->0 only inside the digit run (so the letters of 'UHID'/'AH' are never touched)."""
    if not raw:
        return None
    s = re.sub(r"\s+", "", str(raw)).upper()
    if not s:
        return None
    body = _UHID_PREFIX.sub("", s, count=1)
    if body.startswith("AH"):
        c = canonical_ah(body)
        if c:
            return c
        if len(body) > 2 and re.fullmatch(r"AH[A-Z0-9\-/]+", body):
            return body
        return None
    if re.fullmatch(r"\d{1,3}-\d{3}", body): body = body.replace("-", "")      # thousands written with a hyphen: '24-933' -> 24933
    if not body or not re.fullmatch(r"[0-9O]+", body) or not re.search(r"[0-9]", body):
        return None
    return "UHID-" + body.replace("O", "0")


# ---------- hospital ----------
# Edit keyword lists here; order matters (specific branches before bare "even").
HOSPITALS = {
    "EHBR": ("F8jrPHlVTWsvNtB1Iz0k", ("ehbr", "brigade", "altius")),
    "EHIN": ("qVRaCiMTi0yfVVbFvxnd", ("ehin", "indiranagar", "indira nagar")),
    "EHRC": ("vZmEPseTKP3vS3DrZzrv", ("ehrc", "race course", "racecourse", "rcr")),
}
# Former names that are Even on their own (no "Even" on the letterhead): Altius Hospital became EHBR.
EVEN_ALIASES = ("altius",)
UID_TO_CODE = {u: c for c, (u, _) in HOSPITALS.items()}


def normalize_hospital(raw):
    """-> (hospital_uid, label). Even branches map to their uid; bare 'Even' / 'Even Hospital(s)' -> EHRC.
    Anything else (outside labs, other hospitals) keeps its name with empty uid; empty input -> ('', '')."""
    if not raw or not str(raw).strip():
        return "", ""
    name = re.sub(r"\s+", " ", str(raw)).strip()
    low = name.lower()
    def has(k): return re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", low) is not None
    is_even = has("even") or any(has(c.lower()) for c in HOSPITALS) or any(has(a) for a in EVEN_ALIASES)
    if is_even:
        for code, (uid, keys) in HOSPITALS.items():
            if any(has(k) for k in keys):
                return uid, name
        return HOSPITALS["EHRC"][0], name
    return "", name


# ---------- IP number ----------
_IP_ADM = re.compile(r"^ADM(\d+)/(\d+)$")
_IP_PFX = re.compile(r"^(IPNO|IP|ERN|ER)[\-:#./]*(\d+)$")


def normalize_ip(raw, hospital_uid=""):
    """-> canonical IP/ER number or None. Facility forms: EHRC IP-9999 / ER-999; EHBR IPNO-999 / ERN-999;
    ADM2627/000401 stays as is. Prefix is converted to the facility's own form when the hospital is known;
    bare digits become IP-/IPNO- (an ER encounter then simply fails to match -> fail closed)."""
    if not raw:
        return None
    s = re.sub(r"\s+", "", str(raw)).upper()
    s = re.sub(r"^(?:IPD|IPNUMBER|IP\.NO\.?)[:#]*(?=\d)", "IP", s)
    m = _IP_ADM.match(s)
    if m:
        return f"ADM{m.group(1)}/{m.group(2)}"
    code = UID_TO_CODE.get(hospital_uid, "")
    m = _IP_PFX.match(s)
    if m:
        pfx, num = m.group(1), str(int(m.group(2)))
    elif re.fullmatch(r"\d+", s):
        pfx, num = "IP", str(int(s))
    else:
        return None
    if code == "EHBR":
        pfx = {"IP": "IPNO", "ER": "ERN"}.get(pfx, pfx)
    elif code in ("EHRC", "EHIN"):
        pfx = {"IPNO": "IP", "ERN": "ER"}.get(pfx, pfx)
    return f"{pfx}-{num}"


def ip_uid(canon):
    """Firestore ip_events form: hyphen-stripped (IP-1234 -> IP1234)."""
    return canon.replace("-", "") if canon else None


# ---------- names ----------
HONORIFICS = {"mr", "mrs", "ms", "miss", "master", "dr", "smt", "shri", "sri", "shree", "late", "prof", "mst"}
# Relationship markers are NEVER stripped: the text after them is someone else's name.
_REL = re.compile(r"(?<![a-z])[bwsdcmfh]\s*[./]?\s*/\s*o(?![a-z])|(?<![a-z])[bwsdcmfh]\.\s*o\.|"
                  r"(?<![a-z])(?:guardian|attender|attendant|relative|caretaker|spouse)(?![a-z])|"
                  r"(?<![a-z])(?:sister|brother|uncle|aunt)\s+of(?![a-z])|"
                  r"(?<![a-z])(?:baby|infant|newborn|son|daughter|wife|husband|child|mother|father)(?![a-z])|"
                  r"(?<![a-z])(?:son|daughter|wife|husband|child|mother|father)\s+of(?![a-z])|(?<![a-z])baby\s*of(?![a-z])|(?<![a-z])care\s+of(?![a-z])", re.I)


def has_relationship(raw):
    return bool(raw) and _REL.search(str(raw)) is not None


def name_tokens(raw):
    if not raw:
        return []
    s = str(raw).lower().replace(".", " ")
    s = re.sub(r"[^a-z\s]", " ", s)
    return [t for t in s.split() if t not in HONORIFICS]


_V5_HON = re.compile(r"^(MR|MRS|MS|MISS|MASTER|DR|SMT|SHRI|KUM)\.?\s+")


def _v5_tokens(raw):
    return {t for t in re.findall(r"[A-Z]{2,}", _V5_HON.sub("", str(raw or "").upper()))}


def _v5_close(x, y):
    if x == y: return True
    if len(x) >= 4 and len(y) >= 4 and abs(len(x) - len(y)) <= 1:
        d = [list(range(len(y) + 1))] + [[i + 1] + [0] * len(y) for i in range(len(x))]
        for i in range(len(x)):
            for j in range(len(y)): d[i + 1][j + 1] = min(d[i][j + 1] + 1, d[i + 1][j] + 1, d[i][j] + (x[i] != y[j]))
        return d[-1][-1] <= 1
    return False


def name_agrees_v5(a, b):
    """The name rule of the 11 Dec v5 linking run (build_xlsx5.link), behind the resolver's `name_fuzzy_v5` profile key.
    Tokens are upper-case words of 2+ letters after one leading honorific; a token agrees when equal or, for tokens of
    4+ letters differing in length by at most 1, one edit apart. Needs 2 agreeing tokens (1 when either name has one
    token). Relationship markers (this module's stricter list) still fail."""
    if has_relationship(a) or has_relationship(b): return False
    ta, tb = _v5_tokens(a), _v5_tokens(b)
    if not ta or not tb: return False
    hits = sum(1 for x in ta if any(_v5_close(x, y) for y in tb))
    return hits >= (1 if min(len(ta), len(tb)) == 1 else 2)


def normalize_name(raw):
    return " ".join(name_tokens(raw))


def name_agrees(a, b):
    """Token match after normalisation. Every token of the shorter name must match a distinct token of the
    longer (exact, or initial <-> token starting with it), at least one non-initial exact match, and at least
    two tokens matched unless both names are single-token. No fuzzy matching: fail closed."""
    if has_relationship(a) or has_relationship(b):
        return False
    ta, tb = name_tokens(a), name_tokens(b)
    if not ta or not tb:
        return False
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(short) == 1 and len(long_) > 1:
        return False
    if len(short) < 2 and len(long_) > 1:
        return False
    pool = list(long_)
    exact = 0
    # exact tokens first so initials don't steal them
    rest = []
    for t in short:
        if t in pool and len(t) > 1:
            pool.remove(t); exact += 1
        else:
            rest.append(t)
    for t in rest:
        hit = None
        for p in pool:
            if (len(t) == 1 and p.startswith(t)) or (len(p) == 1 and t.startswith(p)):
                hit = p; break
        if hit is None:
            return False
        pool.remove(hit)
    return exact >= 1


# ---------- age / sex ----------
_AGE_PAIR = re.compile(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|y|months?|mos?|mths?|m|days?|d|weeks?|wks?|w)(?![a-z])")


def parse_age_sex(raw):
    """'45/M', '45 Y / Male', '3 months F', '45yrs, Female', '40 Y, 4 M, 16 D/Female', '9 D/Male' -> (age_years|None, 'M'|'F'|None).
    A bare 'M' after a number is months only next to another unit ('4 M' beside '40 Y'); a lone '45 M' is a 45-year-old male.
    Several units add up; unit letters never count as the sex."""
    if not raw:
        return None, None
    s = str(raw).lower()
    pairs = [(float(n), u) for n, u in _AGE_PAIR.findall(s)]
    multi = any(u != "m" for _, u in pairs)
    use = [(v, u) for v, u in pairs if u != "m" or multi]
    consumed = s
    if use:
        consumed = _AGE_PAIR.sub(lambda mm: " " if (mm.group(2) != "m" or multi) else mm.group(0), s)
    sex = None
    m = re.search(r"(?<![a-z])(female|male|f|m)(?![a-z])", consumed)
    if m:
        sex = "F" if m.group(1).startswith("f") else "M"
    age = None
    for v, u in use:
        age = (age or 0) + (v / 12 if u.startswith("m") else v / 365 if u.startswith("d") else v / 52 if u.startswith("w") else v)
    if age is None:
        m = re.search(r"(\d+(?:\.\d+)?)", s)
        if m: age = float(m.group(1))
    return age, sex


def parse_registry_age(raw):
    return parse_age_sex(raw)[0]


# ---------- dates ----------
def parse_date(raw):
    """ISO date / datetime string or date object -> date | None."""
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:10], f).date()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        return None


# ---------- mobile numbers ----------
def parse_mobile(raw):
    """A printed / registered phone -> the 10-digit Indian mobile (leading 6-9), else None. Strips +91 / 91 / 0 and separators."""
    d = re.sub(r"\D", "", str(raw or ""))
    if len(d) == 12 and d.startswith("91"): d = d[2:]
    elif len(d) == 11 and d.startswith("0"): d = d[1:]
    return d if len(d) == 10 and d[0] in "6789" and len(set(d)) > 2 else None


def parse_mobiles(raw):
    """A list, a postgres array '{+91..,+91..}', JSON text or a plain string -> sorted unique 10-digit mobiles."""
    if raw is None: return []
    items = raw if isinstance(raw, (list, tuple, set)) else re.findall(r"\+?\d[\d \-]{8,}\d", str(raw))
    return sorted({m for m in (parse_mobile(x) for x in items) if m})
