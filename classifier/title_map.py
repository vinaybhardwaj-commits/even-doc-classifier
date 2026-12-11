"""Printed-title -> form_code map from the form catalogue. Side-effect free; shared by v3_tier.py and panel_decide.py
so the title rule cannot drift between them. NOT_A_FORM_TITLE stays in the map: callers must not treat it as a form."""
import csv, os, re

CAT_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "taxonomy", "form_catalogue.csv")


def norm(t): return re.sub(r"\s+", " ", (t or "").strip()).upper()


def load_title_map(path=CAT_CSV, rows=None, hospital=None):
    """Optional per-form `hospitals` column (space/comma/pipe separated hospital codes, e.g. "EHRC EHBR"): a form that lists hospitals only
    takes effect for those. Empty or missing column = every hospital (the behaviour before the column existed). hospital=None = no filtering."""
    rows = list(csv.DictReader(open(path))) if rows is None else rows
    m = {}
    for r in rows:
        hs = {h.upper() for h in re.split(r"[\s,|]+", r.get("hospitals") or "") if h}
        if hospital and hs and hospital.upper() not in hs: continue
        for v in r["title_variants"].split(" | "):
            if v.strip(): m[norm(v)] = r["form_code"]
    return m
