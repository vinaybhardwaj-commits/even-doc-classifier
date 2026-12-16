"""Pre-filing duplicate check. Compares a document about to be filed with the member's EXISTING documents in Even (read-only export of
miscellaneous_documents + all_documents rows for that member: {id, form_type, date, sha256, text}) and marks likely duplicates.
duplicate_of = {id, how, score}. how: hash (identical PDF/page bytes, sha256), text (same form type, dates within DATE_TOL days, token-set
similarity >= TEXT_MIN). A text match needs enough text (MIN_TOKENS) to mean something; short or empty text is never a text duplicate.
Nothing here touches even-prod: callers pass in rows they read."""
import re

DATE_TOL, TEXT_MIN, MIN_TOKENS = 1, 0.90, 25
_TOK = re.compile(r"[a-z0-9]+")


def tokens(text): return set(_TOK.findall((text or "").lower()))


def similarity(a, b):
    """Jaccard on token sets; 0 when either side is short."""
    ta, tb = tokens(a), tokens(b)
    if len(ta) < MIN_TOKENS or len(tb) < MIN_TOKENS: return 0.0
    return len(ta & tb) / len(ta | tb)


def _days(a, b):
    try:
        import datetime as dt
        return abs((dt.date.fromisoformat(str(a)[:10]) - dt.date.fromisoformat(str(b)[:10])).days)
    except ValueError: return None


def find_duplicate(doc, existing):
    """-> {id, how, score} of the best existing match, or None."""
    best = None
    for e in existing:
        if doc.get("sha256") and doc["sha256"] == e.get("sha256"): return {"id": e.get("id"), "how": "hash", "score": 1.0}
        if not doc.get("form_type") or doc.get("form_type") != e.get("form_type"): continue
        gap = _days(doc.get("date"), e.get("date"))
        if gap is None or gap > DATE_TOL: continue
        s = similarity(doc.get("text"), e.get("text"))
        if s >= TEXT_MIN and (best is None or s > best["score"]): best = {"id": e.get("id"), "how": "text", "score": round(s, 4)}
    return best


def mark_duplicates(docs, existing_by_member):
    """docs: [{member, ...}] -> (to_file, duplicates); each duplicate carries duplicate_of. Documents of one batch are not compared with each other."""
    keep, dups = [], []
    for d in docs:
        m = find_duplicate(d, existing_by_member.get(d.get("member"), []))
        (dups if m else keep).append({**d, "duplicate_of": m} if m else d)
    return keep, dups
