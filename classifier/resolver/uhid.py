"""UHID OCR-confusion handling. Near-miss variants are generated from the page read and kept only if in the registry."""
import re
from functools import lru_cache
from ..identity import normalize as N

_GROUPS = ["0689", "17", "56", "38", "27"]
_PAIRS = {("5", "6"), ("3", "8"), ("1", "7"), ("2", "7")} | {(a, b) for a in "0689" for b in "0689" if a != b}
CONFUSABLE = {}
for a, b in list(_PAIRS):
    CONFUSABLE.setdefault(a, set()).add(b); CONFUSABLE.setdefault(b, set()).add(a)
LETTER_TO_DIGIT = {"O": "0", "I": "1", "S": "5", "B": "8"}


def parse(raw):
    """-> (prefix, body, letter_fixes) or None. prefix 'UHID-' (digit body) or 'AH' (alnum body).
    Letters O/I/S/B inside a digit run are mapped to digits and each counts as one confusion."""
    if not raw: return None
    s = re.sub(r"\s+", "", str(raw)).upper()
    body = N._UHID_PREFIX.sub("", s, count=1)
    if not body: return None
    if body.startswith("AH") and len(body) > 2 and re.fullmatch(r"AH[A-Z0-9\-/]+", body):
        rest = body[2:]
        return ("AH", rest, 0) if rest else None
    fixes, out = 0, []
    for ch in body:
        if ch.isdigit(): out.append(ch)
        elif ch == "O": out.append("0")            # normalize_uhid already treats O as 0: exact, not a confusion
        elif ch in LETTER_TO_DIGIT: out.append(LETTER_TO_DIGIT[ch]); fixes += 1
        else: return None
    return ("UHID-", "".join(out), fixes) if out else None


def canon(prefix, body): return prefix + body


@lru_cache(maxsize=4096)
def _expand(body, ops_left):
    """All bodies reachable by <=ops_left edits: confusable substitution, deletion, insertion of any digit."""
    seen = {body: 0}
    frontier = {body}
    for step in range(1, ops_left + 1):
        nxt = set()
        for b in frontier:
            for i, ch in enumerate(b):
                for alt in CONFUSABLE.get(ch, ()):
                    nxt.add(b[:i] + alt + b[i + 1:])
                nxt.add(b[:i] + b[i + 1:])
            for i in range(len(b) + 1):
                for d in "0123456789":
                    nxt.add(b[:i] + d + b[i:])
        for b in nxt:
            if b not in seen: seen[b] = step
        frontier = nxt
    return seen


def near_misses(raw, known, max_ops=2, min_digits=5):
    """-> {canonical_uhid: ops} for registry UHIDs (in `known`) within max_ops OCR-confusion edits of the page read,
    excluding an exact match (ops 0 with no letter fix). Page letters O/I/S/B mapped to digits cost one op each."""
    p = parse(raw)
    if not p: return {}
    prefix, body, fixes = p
    if prefix == "AH":
        digits = re.search(r"\d+$", body)
        if not digits or len(digits.group()) < min_digits - 1: return {}
        head, tail = body[:digits.start()], digits.group()
    else:
        head, tail = "", body
    out = {}
    if len(tail) < min_digits and not (prefix == "AH"): return {}
    budget = max_ops - fixes
    if budget < 0: return {}
    exp = _expand(tail, budget)
    floor = min_digits if prefix != "AH" else min_digits - 1
    if len(known) <= 8:                      # few targets: look them up in the expansion instead of walking it
        pairs = [(k[len(prefix) + len(head):], k) for k in known if k.startswith(prefix + head)]
        items = [(k, exp[t], t) for t, k in pairs if t in exp]
    else:
        items = [(canon(prefix, head + c), o, c) for c, o in exp.items() if canon(prefix, head + c) in known]
    for c, ops, cand in items:
        total = ops + fixes
        if total == 0 or len(cand) < floor: continue
        if c not in out or total < out[c]: out[c] = total
    return out


def equivalent(u1, u2, max_ops=2):
    """True if two normalised UHIDs are equal or within confusion distance (used for page-conflict checks)."""
    if not u1 or not u2: return False
    if u1 == u2: return True
    return u2 in near_misses(u1, {u2}, max_ops, min_digits=4)
