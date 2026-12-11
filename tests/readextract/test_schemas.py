import json
from classifier.readextract import schemas
from conftest import doc_json

def test_identity_in_every_prompt_and_fields():
    for c in schemas.CLASS_FIELDS:
        s = schemas.system_prompt(c)
        for k in schemas.IDENTITY: assert f'"{k}"' in s
        for k in schemas.CLASS_FIELDS[c]: assert f'"{k}"' in s

def test_prompt_is_constant_per_class():
    assert schemas.system_prompt("LAB_REPORT") == schemas.system_prompt("LAB_REPORT")
    assert schemas.system_prompt("LAB_REPORT") != schemas.system_prompt("PRESCRIPTION")

def test_normalize_types_and_dates():
    n = schemas.normalize("PRESCRIPTION", {"identity": {"patient_name": " A ", "document_date": "05/01/2026", "uhid": 12}, "fields": {"medicines": ["x", "", None], "prescription_date": "31/02/2026", "junk": 1}})
    assert n["identity"]["patient_name"] == "A" and n["identity"]["uhid"] == "12"
    assert n["identity"]["document_date"] == "2026-01-05"
    assert n["fields"]["prescription_date"] == "2026-01-05"         # mirrored from document_date (own value was invalid)
    assert n["fields"]["medicines"] == ["x"] and "junk" not in n["fields"]
    assert set(n["fields"]) == set(schemas.CLASS_FIELDS["PRESCRIPTION"])

def test_normalize_garbage():
    n = schemas.normalize("LAB_REPORT", "nope")
    assert n["fields"]["tests"] == [] and all(v is None for v in n["identity"].values())

def test_tests_shape():
    n = schemas.normalize("LAB_REPORT", {"fields": {"tests": [{"param_name": "Hb", "param_value": 12}, {"param_value": 1}, "x"]}})
    assert n["fields"]["tests"] == [{"param_name": "Hb", "param_value": "12", "unit": None}]

def test_missing_required():
    n = schemas.normalize("LAB_REPORT", json.loads(doc_json(tests=False, date=None)))
    assert set(schemas.missing_required("LAB_REPORT", n)) == {"fields.report_date", "fields.tests"}
