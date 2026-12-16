"""Routing: which engine reads a page, which engine extracts a document. Pure functions, no I/O (the table below is the measured routing)."""
import csv, os
from . import schemas

CAT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "taxonomy", "form_catalogue.csv")
L1 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "taxonomy", "even_document_lexicon_l1.csv")

# READ: handwritten or Kannada/bilingual -> Opus; everything else (printed, tables, poor scans, outside reports) and unknown -> Sonnet
READ_ENGINE = {"handwritten": "opus", "kannada": "opus", "default": "sonnet"}
# EXTRACT: (primary, escalation or None). Always on the page image(s), never from OCR text.
EXTRACT_PLAN = {
    "LAB_REPORT": ("gflash", "sonnet"),
    "DISCHARGE_SUMMARY": ("sonnet", None), "PRESCRIPTION": ("sonnet", None), "CLINICAL_NOTES": ("sonnet", None),
    "RADIOLOGY_REPORT": ("sonnet", None), "DIAGNOSTIC_REPORT": ("sonnet", None),
}
DEFAULT_EXTRACT = ("sonnet", None)  # identity block only for classes without a schema

# Opt-in overrides (empty = the measured routing above, unchanged). Filled by the CLI: --medgemma-read printed,unknown / --medgemma-extract LAB_REPORT,...
# read: route reason ("handwritten"|"kannada"|"printed"|"unknown") -> engine; extract: class -> (primary, escalation)
OVERRIDES = {"read": {}, "extract": {}}

_cache = {}


def _tables():
    if not _cache:
        l1 = set()
        with open(L1, newline="", encoding="utf-8") as f:
            l1 = {r["l1_class"] for r in csv.DictReader(f)}
        pulse, family = {}, {}
        with open(CAT, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                pulse[r["form_code"]], family[r["form_code"]] = r["pulse_class"], r["family"]
        _cache.update(l1=l1 | set(schemas.CLASS_FIELDS) | schemas.NO_EXTRACT, pulse=pulse, family=family)
    return _cache


# EHRC form codes that are prescriptions (L1 rule v1.2) although the catalogue files them under PATIENT_CHART / CLINICAL_NOTES
PRESCRIPTION_CODES = {"REGULAR_DRUG_PRESCRIPTIONS", "NARCOTIC_PRESCRIPTION", "VARIABLE_DOSE_PRESCRIPTION", "PULSE_PRESCRIPTION_PRINTOUT"}
# Labels outside the catalogue that mean "no content": never read or extracted
BLANK_CODES = {"BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD", "BLANK_TEMPLATE"}
# Form codes the bake-off sampled as its handwritten stratum
HANDWRITTEN_CODES = {"HANDWRITTEN_NOTE_UNTITLED", "PROGRESS_NOTE", "OPERATIVE_NOTE_HANDWRITTEN", "REGULAR_DRUG_PRESCRIPTIONS", "ER_ASSESSMENT_AND_OBSERVATION",
                     "NURSES_PROGRESS_NOTES", "CROSS_CONSULT_REPLY", "OPD_RECORD", "NARCOTIC_PRESCRIPTION"}

_PULSE_L1 = {"LAB_REPORTS": "LAB_REPORT", "RADIOLOGY_REPORTS": "RADIOLOGY_REPORT"}


def resolve_class(label, l1=None):
    """Existing page label (L1 class or EHRC form_code, optionally an explicit l1) -> L1 class used for routing."""
    t = _tables()
    if (label or "").upper() in BLANK_CODES:
        return "BLANK"
    if label in PRESCRIPTION_CODES:
        return "PRESCRIPTION"
    for c in (l1, label):
        if c and c.upper() in t["l1"]:
            return c.upper()
    p = t["pulse"].get(label)
    if p in ("LAB_REPORTS", "RADIOLOGY_REPORTS", "DIAGNOSTIC_REPORT", "DISCHARGE_SUMMARY"):
        return _PULSE_L1.get(p, p)
    if t["family"].get(label) == "CLINICAL_NOTES":
        return "CLINICAL_NOTES"
    return p if p in ("CONSENT_FORM", "INVOICE") else "OTHER"


def label_hints(label):
    """Cheap flags that follow from the label alone (e.g. HANDWRITTEN_NOTE_UNTITLED)."""
    return {"handwritten": True} if (label or "").upper() in HANDWRITTEN_CODES or "HANDWRITTEN" in (label or "").upper() else {}


def read_engine(handwritten=None, kannada=None):
    """-> (engine, reason). None flags mean unknown -> Sonnet."""
    if kannada:
        name, why = READ_ENGINE["kannada"], "kannada"
    elif handwritten:
        name, why = READ_ENGINE["handwritten"], "handwritten"
    else:
        name, why = READ_ENGINE["default"], "unknown" if handwritten is None and kannada is None else "printed"
    return OVERRIDES["read"].get(why, name), why


def extract_plan(cls):
    """-> (primary, escalation) or None when the class is not extracted."""
    if cls in schemas.NO_EXTRACT:
        return None
    return OVERRIDES["extract"].get(cls) or EXTRACT_PLAN.get(cls, DEFAULT_EXTRACT)


def reads(cls):
    return cls not in schemas.NO_READ
