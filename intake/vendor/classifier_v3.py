"""Vendored from even-doc-classifier (commit in ./COMMIT): v3 title rule (classifier/v3_tier.py),
catalogue prompt (classifier/v3_readers.py catalogue_prompt) and class merge map (classifier/v3_final.py).
Adapted only to take paths relative to this directory and to avoid running at import time."""
import csv, os, re
from .title_map import norm

HERE = os.path.dirname(os.path.abspath(__file__))
CAT = os.path.join(HERE, "form_catalogue.csv")
MERGE = {"ADVICE_ON_DISCHARGE": "DISCHARGE_SUMMARY"}
NON = {"BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD"}
NOT_A_FORM = NON | {"NOT_A_FORM_TITLE"}   # title-map targets that never decide a form (v1.3.1)
# Bare titles v1.3.1 removed on purpose (ambiguous): neither decide a form nor count as a catalogue gap.
KNOWN_AMBIGUOUS = {"CONSENT", "CONSENT FORM"}


def load_catalogue():
    return {r["form_code"]: r for r in csv.DictReader(open(CAT, encoding="utf-8"))}


class TitleMap(dict):
    """title -> form code, equal to the upstream map; `ambiguous` holds titles listed under more than one form
    (or as a non-form and a form). Those fail closed to the panel instead of letting last-wins decide."""
    def __init__(self):
        super().__init__()
        self.ambiguous = set()


def title_map(cat=None):
    cat = cat or load_catalogue()
    m = TitleMap()
    for r in cat.values():
        for v in r["title_variants"].split(" | "):
            if v.strip():
                k, f = norm(v), r["form_code"]
                if k in m and MERGE.get(m[k], m[k]) != MERGE.get(f, f):
                    m.ambiguous.add(k)
                m[k] = f
    return m


def title_rule(printed_title, tmap):
    """Tier 1: printed title found in the catalogue -> form code, else None."""
    n = norm(printed_title)
    f = None if n in getattr(tmap, "ambiguous", ()) else tmap.get(n)
    return None if (not f or f in NOT_A_FORM) else MERGE.get(f, f)


def is_unknown_title(printed_title, tmap):
    """A printed title that is not in the catalogue at all (a catalogue gap). Known non-form titles are not gaps."""
    n = norm(printed_title)
    return bool(n) and n not in tmap and n not in KNOWN_AMBIGUOUS


def catalogue_prompt():
    rows = [r for r in load_catalogue().values() if r["form_code"] != "NOT_A_FORM_TITLE"]
    lines = []
    for r in rows:
        cue = f" Untitled look: {r['untitled_cues']}" if r.get("untitled_cues") else ""
        lines.append(f"{r['form_code']}: {r['form_name']} [{r['family']}].{cue}")
    text = ("You classify single scanned pages from the inpatient paper records of an Indian hospital (Even Hospital, Bengaluru). "
            "Pick the ONE form code that best describes this page. Use the printed form title when present; otherwise layout and content. "
            "Use BLANK_OR_STRUCK_THROUGH for an unfilled or struck-through form page, SEPARATOR_OR_NON_RECORD for scanner separators or non-records.\n"
            "Form catalogue:\n" + "\n".join(lines) +
            '\nAnswer with JSON only: {"form_code": "<code>", "printed_title": "<form title as printed, or empty>"}. Never output patient names, numbers or identifiers.')
    return text, {r["form_code"] for r in rows}
