"""Split one scanned file (ordered, classified pages) into separate documents.

Page dict keys: page (int), cls (l1 class or EHRC form_code; also accepted as form_code/final/l1),
printed_title (str, may be empty), blank (bool/None).
Segment: {start_page, end_page, cls, reason}.
Rules: a new document starts where the class changes, or where a printed title of a known
catalogue form appears even though the class repeats. Untitled / same-class / blank pages continue
the open document. A blank page never starts a document.
"""
import csv, os, re

_CAT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "taxonomy", "form_catalogue.csv")
_norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def load_titles(path=_CAT):
    """normalised title variant -> form_code (NOT_A_FORM_TITLE excluded; variants under 6 chars skipped)."""
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["form_code"] == "NOT_A_FORM_TITLE":
                continue
            for v in (r.get("title_variants") or "").split("|"):
                n = _norm(v)
                if len(n) >= 6:
                    out.setdefault(n, r["form_code"])
    return out


_TITLES = None


def title_form(title, titles=None):
    """Catalogue form code whose title variant equals/appears in the printed title, else None."""
    global _TITLES
    if titles is None:
        if _TITLES is None:
            _TITLES = load_titles()
        titles = _TITLES
    t = _norm(title)
    if not t:
        return None
    if t in titles:
        return titles[t]
    best = None
    for v, code in titles.items():
        if v in t and (best is None or len(v) > len(best[0])):
            best = (v, code)
    return best[1] if best else None


def page_cls(p):
    for k in ("cls", "form_code", "final", "l1"):
        if p.get(k):
            return p[k]
    return None


def segment(pages, titles=None, title_split=True):
    pages = sorted(pages, key=lambda p: p["page"])
    segs, cur, lead = [], None, []   # lead: blank pages before the first document
    for p in pages:
        c, blank = page_cls(p), bool(p.get("blank"))
        if blank:
            if cur: cur["end_page"] = p["page"]
            else: lead.append(p["page"])
            continue
        tf = title_form(p.get("printed_title"), titles) if title_split else None
        reason = None
        if cur is None: reason = "first"
        elif c != cur["cls"]: reason = "class_change"
        elif tf and tf == c: reason = "repeat_title"
        if reason:
            cur = {"start_page": p["page"], "end_page": p["page"], "cls": c, "reason": reason, "_form": tf}
            if reason == "first" and lead:
                cur["start_page"] = lead[0]
            segs.append(cur)
        else:
            cur["end_page"] = p["page"]
            cur["_form"] = cur["_form"] or tf
    if cur is None and lead:  # all blank
        segs.append({"start_page": lead[0], "end_page": lead[-1], "cls": None, "_form": None, "reason": "all_blank"})
    for s in segs: s.pop("_form")
    return segs
