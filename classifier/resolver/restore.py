"""Restore rules (Opus audit of the 2,616 v5 links v7 dropped; 45 of 50 sampled were the same patient, 0 wrong, 5 unclear). A document the
resolver left unlinked is linked to its FOLDER's patient (the UHID in the folder path, registered to exactly one individual) only when ALL
of its rule's conditions hold; everything else stays unlinked for review. Rules (reason that dropped the document -> conditions):
  other_registered_uhid : a page UHID is within 1 confusable-digit edit of the folder UHID, name similarity >= 0.85 to the folder patient,
                          age within 2 y, sex agrees, and the registrant of the page UHID has a name that disagrees.
  external_issuer       : the page's number digits equal the folder UHID, the page name agrees, no age conflict, and no non-Even institution read.
  no_uhid               : (UHD-/hyphenated UHIDs are normalised in identity.normalize) the folder patient's name, age and sex all agree.
                          The missing R4 (model) run is NOT done here: those documents stay for review until R4 is budgeted.
  name_mismatch         : page UHID equals the folder UHID or is 1 edit off, sex agrees, name token overlap >= 0.7; an age conflict alone -> review.
  folder_only_name_disagrees : the page name agrees with the folder patient on >= 2 name tokens."""
import re
from ..identity import normalize as N
from . import names as NM

CONFUSABLE = {frozenset(p) for p in ("08", "06", "09", "68", "56", "58", "38", "17", "27", "49", "14")}
RULES = {"other_registered_uhid": "other_registered_uhid", "external_issuer": "external_issuer", "no_uhid": "no_uhid", "name_mismatch": "name_mismatch",
         "folder_only_name_disagrees": "folder_only"}
AGE_TOL = 2.0
_UHID_DIR = re.compile(r"^(?:UHID[\s_\-]*)?(\d{3,})$", re.I)
_IP_DIR = re.compile(r"^(?:IP[\s_\-]*)?\d+", re.I)
_STEM = re.compile(r"^(\d{3,})_\d")


def folder_uhid(path):
    """UHID digits of the patient folder in a scanned-file path: a digits-only (or 'UHID n') directory followed by an IP / admission
    directory (or last), else the number leading the file name ('14708_07_26.pdf'). None when the path names none."""
    parts = [x for x in str(path or "").replace("\\", "/").split("/") if x]
    dirs, name = parts[:-1], (parts[-1] if parts else "")
    for i, d in enumerate(dirs):
        m = _UHID_DIR.match(d.strip())
        if m and (i + 1 == len(dirs) or _IP_DIR.match(dirs[i + 1].strip())): return m.group(1).lstrip("0")
    m = _STEM.match(name)
    return m.group(1).lstrip("0") if m else None


def folder_individual(path, reg):
    d = folder_uhid(path)
    ids = {i for u in ([f"UHID-{d}"] if d else []) for i in reg.by_uhid.get(u, [])}
    return reg.inds[next(iter(ids))] if len(ids) == 1 else None


def digits(u): return re.sub(r"\D", "", str(u or "")).lstrip("0")


def conf_edit1(a, b):
    """Same length, one position differs and the two digits are an OCR-confusable pair."""
    if not a or len(a) != len(b): return False
    diff = [(x, y) for x, y in zip(a, b) if x != y]
    return len(diff) == 1 and frozenset(diff[0]) in CONFUSABLE


def lev_le1(a, b):
    if a == b: return True
    if abs(len(a) - len(b)) > 1: return False
    if len(a) == len(b): return sum(x != y for x, y in zip(a, b)) == 1
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return any(l[:i] + l[i + 1:] == s for i in range(len(l)))


def _tok_match(x, y): return x == y or (len(x) >= 4 and len(y) >= 4 and lev_le1(x, y))


def token_overlap(a, b):
    """-> (matching tokens, overlap = matches / the shorter side's token count), tokens of 2+ letters, exact or one edit apart (4+ letters)."""
    ta = [t for t in N.name_tokens(a) if len(t) > 1]; tb = [t for t in N.name_tokens(b) if len(t) > 1]
    if not ta or not tb: return 0, 0.0
    pool, n = list(tb), 0
    for x in ta:
        hit = next((y for y in pool if _tok_match(x, y)), None)
        if hit is not None: pool.remove(hit); n += 1
    return n, n / min(len(ta), len(tb))


def best_overlap(ev_names, ind):
    best = (0, 0.0)
    for a in ev_names:
        if N.has_relationship(a): continue
        for b in ind["names"]:
            o = token_overlap(a, b)
            if o > best: best = o
    return best


def _names(ev): return [n for n in ([ev["name"]] + list(ev["names"])) if n]


def _sex_ok(ev, ind): return bool(ev["sex"]) and ev["sex"] == ind["gender"]


def _age_ok(ev, ind, need):
    if ev["age"] is None or ind["age"] is None: return not need
    return abs(ev["age"] - ind["age"]) <= AGE_TOL


def _page_digits(ev): return ({digits(u) for u in ev["uhids"]} | {digits(u) for u in ev["uhid_raw"]} | {digits(u) for u in ev["external_ids"]}) - {""}


def _name_agrees(ev, ind):
    return any(N.name_agrees(a, b) or N.name_agrees_v5(a, b) for a in _names(ev) for b in ind["names"])


def decide(reason, ev, ind, reg):
    """-> rule name when the document may take the folder patient `ind`, else None."""
    rule = RULES.get(reason)
    if not rule or ev["rel"] or ev["baby"]: return None
    f = digits(ind["kx_uhid"])
    if rule == "other_registered_uhid":
        for u in ev["uhids"]:
            d = digits(u)
            if d == f or not conf_edit1(d, f): continue
            others = [reg.inds[i] for i in reg.by_uhid.get(u, []) if i != ind["individual_id"]]
            if others and all(not N.name_agrees(a, b) and (NM.similarity(a, b) or 0) < 0.6 for o in others for a in _names(ev) for b in o["names"]) \
                    and max([NM.similarity(a, b) or 0 for a in _names(ev) for b in ind["names"]] or [0]) >= 0.85 and _age_ok(ev, ind, True) and _sex_ok(ev, ind):
                return rule
        return None
    if rule == "external_issuer":
        if f in _page_digits(ev) and _name_agrees(ev, ind) and _age_ok(ev, ind, False) and not any(v == "other_institution" for v in ev["page_issuer"].values()): return rule
        return None
    if rule == "no_uhid":
        return rule if _name_agrees(ev, ind) and _age_ok(ev, ind, True) and _sex_ok(ev, ind) else None
    if rule == "name_mismatch":
        near = any(d == f or lev_le1(d, f) for d in _page_digits(ev) if d)
        ov = best_overlap(_names(ev), ind)[1]
        return rule if near and _sex_ok(ev, ind) and ov >= 0.7 and (ev["age"] is None or ind["age"] is None or abs(ev["age"] - ind["age"]) <= AGE_TOL) else None
    if rule == "folder_only":
        sex_bad = bool(ev["sex"]) and bool(ind["gender"]) and ev["sex"] != ind["gender"]
        age_bad = ev["age"] is not None and ind["age"] is not None and abs(ev["age"] - ind["age"]) > AGE_TOL
        return rule if best_overlap(_names(ev), ind)[0] >= 2 and not sex_bad and not age_bad else None      # a sex / age mismatch -> review
    return None
