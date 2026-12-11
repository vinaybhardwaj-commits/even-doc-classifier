"""Name similarity across honorifics, initials, token order, transliteration and vowel/double-letter drift.
Blend of edit-distance ratio on the plain token and on a phonetic key. Relationship markers are handled by callers."""
import re
from functools import lru_cache
from ..identity import normalize as N

_DIGRAPHS = [("ksh", "ks"), ("sch", "s"), ("sh", "s"), ("zh", "s"), ("ph", "f"), ("th", "t"), ("dh", "d"), ("kh", "k"),
             ("gh", "g"), ("bh", "b"), ("jh", "j"), ("ch", "c"), ("ck", "k"), ("x", "ks"), ("q", "k"), ("w", "v"), ("z", "s")]
_BABY = re.compile(r"(?<![a-z])(?:baby|infant|newborn)(?![a-z])|(?<![a-z])babyof(?![a-z])|(?<![a-z])b\s*[./]?\s*/\s*o(?![a-z])|(?<![a-z])b\.\s*o\.|(?<![a-z])baby\s+of", re.I)
_SPLIT = re.compile(r"(?<![a-z])(?:baby\s*of|b\s*[./]?\s*/\s*o|b\.\s*o\.|baby|infant|newborn)(?![a-z])\.?", re.I)


@lru_cache(maxsize=1 << 20)
def lev(a, b):
    if a == b: return 0
    if not a or not b: return max(len(a), len(b))
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def ratio(a, b):
    m = max(len(a), len(b))
    return 1.0 if m == 0 else 1.0 - lev(a, b) / m


@lru_cache(maxsize=1 << 20)
def phon(tok):
    s = re.sub(r"[^a-z]", "", tok.lower())
    if re.fullmatch(r"m[ou]h+a?mm?[aeiu]d", s): return "muhamad"      # Mohammed / Muhammad / Mohamad
    for a, b in _DIGRAPHS: s = s.replace(a, b)
    s = s.replace("c", "k")
    s = re.sub(r"(?<!^)y", "i", s)
    s = s.translate(str.maketrans("eo", "iu"))
    s = re.sub(r"(.)\1+", r"\1", s)
    if len(s) > 3 and s.endswith("a"): s = s[:-1]
    return s


def _added_final_consonant(a, b):
    s, l = sorted((a, b), key=len)
    return len(l) == len(s) + 1 and len(s) <= 5 and l.startswith(s) and l[-1] not in "aeiouy"


@lru_cache(maxsize=1 << 20)
def token_sim(a, b):
    if a == b: return 1.0
    if _added_final_consonant(a, b): return min(0.8, 0.3 * ratio(a, b) + 0.7 * ratio(phon(a), phon(b)))   # Rafi != Rafiq, Ali != Alim
    return 0.3 * ratio(a, b) + 0.7 * ratio(phon(a), phon(b))


def is_baby(raw): return bool(raw) and _BABY.search(str(raw)) is not None


def baby_parent_name(raw):
    """'Baby of Priya R' / 'B/O Priya R' -> 'Priya R' (the text after the marker)."""
    parts = _SPLIT.split(str(raw or ""), maxsplit=1)
    return parts[-1].strip(" .:-") if len(parts) > 1 else ""


@lru_cache(maxsize=1 << 20)
def similarity(a, b):
    """-> float in [0,1]; None when either side has no usable tokens. Callers must handle relationship markers first
    (this function ignores them: it only looks at letters). Initials count only as weak support."""
    ta, tb = N.name_tokens(a), N.name_tokens(b)
    if not ta or not tb: return None
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    pairs = []
    for i, s in enumerate(short):
        for j, l in enumerate(long_):
            if len(s) == 1 or len(l) == 1:
                v = 0.7 if (s[0] == l[0]) else 0.0
            else:
                v = token_sim(s, l)
            pairs.append((v, i, j))
    pairs.sort(reverse=True)
    used_s, used_l, tot, strong, weak_pair = set(), set(), 0.0, 0, False
    for v, i, j in pairs:
        if i in used_s or j in used_l: continue
        used_s.add(i); used_l.add(j); tot += v
        if v >= 0.85 and len(short[i]) > 1 and len(long_[j]) > 1: strong += 1
        elif len(short[i]) > 1 and len(long_[j]) > 1: weak_pair = True
    score = tot / len(short) * max(0.8, 1 - 0.05 * (len(long_) - len(short)))
    if strong == 0: score = min(score, 0.6)
    if weak_pair: score = min(score, 0.8)       # one differing full token (Rafi/Rafiq next to an exact Syed) is not agreement
    if len(short) == 1 and len(long_) > 1: score = min(score, 0.7)
    if len(ta) != len(tb) and min(len(t) for t in ta + tb) > 1:      # split / joined spelling: 'Shree Devi' ~ 'Sridevi'
        score = max(score, token_sim("".join(ta), "".join(tb)))
    return round(score, 4)


def share_token(a, names):
    """True when any name token (len > 1) of `a` matches any token of any name in `names`: exact, phonetic, or one OCR-variant edit."""
    ta = [t for t in N.name_tokens(a) if len(t) > 1]
    tb = [t for n in names for t in N.name_tokens(n) if len(t) > 1]
    return any(x == y or phon(x) == phon(y) or token_sim(x, y) >= 0.75 or (min(len(x), len(y)) >= 4 and lev(x, y) <= 1) for x in ta for y in tb)
