"""UHID OCR-confusion handling. Near-miss variants are generated from the page read and kept only if in the registry."""
import re
from functools import lru_cache
from ..identity import normalize as N

_GROUPS = ["0689", "17", "56", "38", "27"]
_PAIRS = {("5", "6"), ("3", "8"), ("1", "7"), ("2", "7")} | {(a, b) for a in "0689" for b in "0689" if a != b}
CONFUSABLE = {}
for a, b in list(_PAIRS):
    CONFUSABLE.setdefault(a, set()).add(b); CONFUSABLE.setdefault(b, set()).add(a)
_AH_CANON = re.compile(r"AH\d{4}/\d{6}")
LETTER_TO_DIGIT = {"O": "0", "I": "1", "S": "5", "B": "8"}


def parse(raw):
    """-> (prefix, body, letter_fixes) or None. prefix 'UHID-' (digit body) or 'AH' (alnum body).
    Letters O/I/S/B inside a digit run are mapped to digits and each counts as one confusion."""
    if not raw: return None
    s = re.sub(r"\s+", "", str(raw)).upper()
    body = N._UHID_PREFIX.sub("", s, count=1)
    if not body: return None
    if body.startswith("AH") and len(body) > 2 and (N.canonical_ah(body) or re.fullmatch(r"AH[A-Z0-9\-/]+", body)):
        rest = (N.canonical_ah(body) or body)[2:]        # Altius reads are canonical AHyyyy/nnnnnn: edits reach the sequence only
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
    """Bodies reachable by <=ops_left edits. Substitution only from the confusion table, each position at most once (no
    chains like 2->7->1); at most ONE length change (a dropped digit = insert any digit, or a doubled digit = delete one of
    two equal neighbours), so delete+insert can never act as an arbitrary substitution and a transposition is never a
    'confusion'. -> {variant: ops}"""
    seen = {}
    starts = [(body, 0)]
    if ops_left >= 1:
        starts += [(body[:i] + body[i + 1:], 1) for i in range(1, len(body)) if body[i] == body[i - 1]]
        starts += [(body[:i] + d + body[i:], 1) for i in range(len(body) + 1) for d in "0123456789"]
    def subs(b, pos0, left, cost):
        if b not in seen or cost < seen[b]: seen[b] = cost
        if left == 0: return
        for i in range(pos0, len(b)):
            for alt in CONFUSABLE.get(b[i], ()):
                subs(b[:i] + alt + b[i + 1:], i + 1, left - 1, cost + 1)
    for b, c in starts: subs(b, 0, ops_left - c, c)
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
    """True if two normalised UHIDs are equal or differ only by <=max_ops table substitutions (same length)."""
    if not u1 or not u2: return False
    if u1 == u2: return True
    if len(u1) != len(u2): return False
    if _AH_CANON.fullmatch(u1) or _AH_CANON.fullmatch(u2):          # Altius: the financial year is never an OCR edit
        if not (_AH_CANON.fullmatch(u1) and _AH_CANON.fullmatch(u2)) or u1[:7] != u2[:7]: return False
    diff = [(a, b) for a, b in zip(u1, u2) if a != b]
    return len(diff) <= max_ops and all(b in CONFUSABLE.get(a, ()) for a, b in diff)
