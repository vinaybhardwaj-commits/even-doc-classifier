"""Extraction schemas aligned to Even docclassify field names (see docs/EXTRACT-SCHEMAS.md).
Field types: str | date | list | tests (list of {param_name, param_value, unit}). Every class carries the identity block."""
import re, datetime

IDENTITY = {"uhid": "str", "ip_number": "str", "patient_name": "str", "age_sex": "str", "hospital": "str", "document_date": "date"}

CLASS_FIELDS = {
    "LAB_REPORT": {"report_date": "date", "tests": "tests"},
    "DISCHARGE_SUMMARY": {"admission_date": "date", "discharge_date": "date", "diagnoses": "list", "procedure_types": "list",
                          "medicines": "list", "tests_prescribed_post_discharge": "list", "followup_date": "date",
                          "diet_advice": "str", "discharge_advice": "str"},
    "PRESCRIPTION": {"doctor_name": "str", "prescription_date": "date", "diagnosis": "list", "symptoms": "list", "medicines": "list", "tests": "list"},
    "CLINICAL_NOTES": {"note_date": "date", "doctor_name": "str", "diagnosis": "list", "symptoms": "list", "medicines": "list", "plan": "str"},
    "RADIOLOGY_REPORT": {"modality": "str", "body_part": "str", "impression": "str", "report_date": "date", "reporting_doctor": "str"},
    "DIAGNOSTIC_REPORT": {"modality": "str", "body_part": "str", "impression": "str", "report_date": "date", "reporting_doctor": "str"},
}
# Classes with no class schema still get the identity block (Sonnet on image), except these (no patient identity expected / no text worth reading).
NO_EXTRACT = {"BLANK", "RADIOLOGY_IMAGE", "CLINICAL_PHOTO", "BANK_DOCUMENT", "TC_DOCS", "NON_MEDICAL"}
NO_READ = {"BLANK", "RADIOLOGY_IMAGE", "CLINICAL_PHOTO"}

# Fields whose emptiness triggers escalation (LAB_REPORT) and that drive the document confidence.
REQUIRED = {
    "LAB_REPORT": [("identity", "patient_name"), ("fields", "report_date"), ("fields", "tests")],
    "DISCHARGE_SUMMARY": [("identity", "patient_name"), ("fields", "admission_date"), ("fields", "discharge_date"), ("fields", "diagnoses")],
    "PRESCRIPTION": [("identity", "patient_name"), ("fields", "doctor_name"), ("fields", "prescription_date")],
    "CLINICAL_NOTES": [("identity", "patient_name"), ("fields", "note_date")],
    "RADIOLOGY_REPORT": [("identity", "patient_name"), ("fields", "modality"), ("fields", "impression")],
    "DIAGNOSTIC_REPORT": [("identity", "patient_name"), ("fields", "modality"), ("fields", "impression")],
}
DEFAULT_REQUIRED = [("identity", "patient_name")]

_SHAPE = {"str": "str|null", "date": '"YYYY-MM-DD"|null', "list": "[str]", "tests": '[{"param_name": str, "param_value": str, "unit": str|null}]'}


def required(cls):
    return REQUIRED.get(cls, DEFAULT_REQUIRED)


def shape(cls):
    ident = ", ".join(f'"{k}": {_SHAPE[t]}' for k, t in IDENTITY.items())
    flds = ", ".join(f'"{k}": {_SHAPE[t]}' for k, t in CLASS_FIELDS.get(cls, {}).items())
    return '{"identity": {' + ident + '}, "fields": {' + flds + "}}"


_RULES = ("Read only what is visible on the page images; null or [] when absent; never invent. patient_name is the patient, never the doctor. "
          "uhid and ip_number exactly as written. age_sex as written (e.g. 45/M). hospital is the issuing hospital or lab. "
          "Dates are dd/mm/yyyy unless printed otherwise; output YYYY-MM-DD only when day, month and year are all legible, else null. "
          "document_date is the date of the document itself. Medicines are drug names only, without dose. "
          "Lab tests: one entry per analyte row, param_value as written. When several pages are given they are one document: combine them.")


def system_prompt(cls):
    """Constant per class, so the Bedrock prefix is byte-identical across calls."""
    what = cls.replace("_", " ").lower()
    return (f"You extract structured fields from the scanned pages of one Indian hospital document (printed or handwritten). The document is a {what}. "
            f"Reply with ONLY a JSON object of this shape: {shape(cls)}. {_RULES}")


# ---- normalisation -------------------------------------------------------------------------------------------------
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DMY = re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$")


def norm_date(v):
    if not isinstance(v, str):
        return None
    v = v.strip()
    m = _DATE.match(v) or None
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = _DMY.match(v)
        if not m:
            return None
        d, mo, y = map(int, m.groups())
    try:
        datetime.date(y, mo, d)
    except ValueError:
        return None
    if not 1900 <= y <= 2100:
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _s(v):
    if v is None or isinstance(v, (dict, list)):
        return None
    v = str(v).strip()
    return v or None


def _coerce(v, t):
    if t == "str":
        return _s(v)
    if t == "date":
        return norm_date(v)
    if t == "list":
        return [x for x in (_s(i) for i in v) if x] if isinstance(v, list) else []
    out = []
    for r in v if isinstance(v, list) else []:
        if isinstance(r, dict) and _s(r.get("param_name")):
            out.append({"param_name": _s(r.get("param_name")), "param_value": _s(r.get("param_value")), "unit": _s(r.get("unit"))})
    return out


def normalize(cls, raw):
    """raw model JSON -> {"identity": {...}, "fields": {...}} with every key present and typed. Unknown keys dropped."""
    raw = raw if isinstance(raw, dict) else {}
    ri, rf = raw.get("identity") or {}, raw.get("fields") or {}
    ri = ri if isinstance(ri, dict) else {}
    rf = rf if isinstance(rf, dict) else {}
    ident = {k: _coerce(ri.get(k), t) for k, t in IDENTITY.items()}
    flds = {k: _coerce(rf.get(k), t) for k, t in CLASS_FIELDS.get(cls, {}).items()}
    # document_date mirrors the class date (report/prescription/note date) when only one was read
    for k in ("report_date", "prescription_date", "note_date"):
        if k in flds:
            if ident["document_date"] is None:
                ident["document_date"] = flds[k]
            elif flds[k] is None:
                flds[k] = ident["document_date"]
    return {"identity": ident, "fields": flds}


def is_empty(v):
    return v is None or v == [] or v == ""


def missing_required(cls, norm):
    return [f"{sec}.{k}" for sec, k in required(cls) if is_empty(norm[sec][k])]
