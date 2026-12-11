"""Printed-title -> form_code map from the form catalogue. Side-effect free; shared by v3_tier.py and panel_decide.py
so the title rule cannot drift between them. NOT_A_FORM_TITLE stays in the map: callers must not treat it as a form.

Catalogue v1.4 adds a column hospital_title_variants ("EHBR:TITLE | ..."): titles that mean a form only at one hospital.
They join the map only when the caller passes that hospital, and then win over a global variant of the same text.
Without hospital (or with a v1.3.1 catalogue, which has no such column) the map is exactly the global one."""
import csv, os, re

TAXONOMY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "taxonomy")
CAT_CSV = os.path.join(TAXONOMY, "form_catalogue.csv")            # v1.3.1, the default; never edited for v1.4
CAT_CSV_V14 = os.path.join(TAXONOMY, "form_catalogue_v1.4.csv")
HOSPITAL_COL = "hospital_title_variants"


def norm(t): return re.sub(r"\s+", " ", (t or "").strip()).upper()


def hospital_variants(row):
    """[(hospital, title), ...] from a row's hospital_title_variants cell ('' or missing -> [])."""
    out = []
    for v in (row.get(HOSPITAL_COL) or "").split(" | "):
        h, sep, t = v.partition(":")
        if sep and h.strip() and t.strip(): out.append((h.strip().upper(), t))
    return out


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
    if hospital:
        h = hospital.strip().upper()
        for r in rows:
            for hv, t in hospital_variants(r):
                if hv == h: m[norm(t)] = r["form_code"]
    return m
