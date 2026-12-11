"""Catalogue form -> Even `MedicalDocumentType` (contract section 5: the catalogue's pulse_class already equals the enum names, so it maps 1:1;
the finer form_code travels in document.name / group_name). docs/filing/form_type_map.csv is generated from this module (`python -m classifier.run.filing_types`)."""
import csv, os, sys

ENUM = {"UNKNOWN": 0, "LAB_REPORT": 1, "RADIOLOGY_REPORT": 2, "DIAGNOSTIC_REPORT": 3, "PRESCRIPTION": 4, "DISCHARGE_SUMMARY": 5, "INVOICE": 6, "OTHER": 10, "MISC_IMAGES": 12,
        "RADIOLOGY_REPORTS": 19, "LAB_REPORTS": 20, "PATIENT_CHART": 31, "CONSENT_FORM": 32, "TC_DOCS": 35}       # the subset we use; numbers as in the contract
PULSE_TO_TYPE = {"PATIENT_CHART": "PATIENT_CHART", "CONSENT_FORM": "CONSENT_FORM", "LAB_REPORTS": "LAB_REPORTS", "RADIOLOGY_REPORTS": "RADIOLOGY_REPORTS", "DIAGNOSTIC_REPORT": "DIAGNOSTIC_REPORT",
                 "INVOICE": "INVOICE", "DISCHARGE_SUMMARY": "DISCHARGE_SUMMARY", "MISC_IMAGES": "MISC_IMAGES"}
FORBIDDEN = {"TC_DOCS", "PRESCRIPTION"}        # trigger other pipelines (contract): never assigned
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
CATALOGUES = ("taxonomy/form_catalogue.csv", "taxonomy/form_catalogue_v1.4.csv")      # v1.3.1 (154 forms) then v1.4 (adds EHBR forms)
TABLE = os.path.join(ROOT, "docs", "filing", "form_type_map.csv")


def type_of(pulse_class):
    """pulse_class -> MedicalDocumentType name. An unknown / missing class is OTHER, never a guess."""
    t = PULSE_TO_TYPE.get(pulse_class or "")
    assert t not in FORBIDDEN
    return t or "OTHER"


def rows():
    seen, out = set(), []
    for rel in CATALOGUES:
        with open(os.path.join(ROOT, rel), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["form_code"] in seen: continue
                seen.add(r["form_code"])
                t = "OTHER" if r["form_code"] == "NOT_A_FORM_TITLE" else type_of(r["pulse_class"])
                out.append({"form_code": r["form_code"], "form_name": r["form_name"], "pulse_class": r["pulse_class"], "medical_document_type": t, "enum_number": ENUM[t], "catalogue": os.path.basename(rel)})
    return out


def table_text():
    import io
    buf = io.StringIO(newline=""); w = csv.DictWriter(buf, fieldnames=["form_code", "form_name", "pulse_class", "medical_document_type", "enum_number", "catalogue"], lineterminator="\n")
    w.writeheader(); w.writerows(rows()); return buf.getvalue()


if __name__ == "__main__":
    open(TABLE, "w", encoding="utf-8", newline="").write(table_text()); print(f"wrote {TABLE}", file=sys.stderr)
