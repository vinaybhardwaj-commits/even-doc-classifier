import csv
from classifier.readextract import router, schemas

def test_read_routing_table():
    assert router.read_engine(True, False) == ("opus", "handwritten")
    assert router.read_engine(False, True) == ("opus", "kannada")
    assert router.read_engine(True, True)[0] == "opus"
    assert router.read_engine(False, False) == ("sonnet", "printed")
    assert router.read_engine(None, None) == ("sonnet", "unknown")   # unknown -> Sonnet
    assert router.read_engine(None, False)[0] == "sonnet"

def test_document_ai_and_flash_never_primary_readers():
    assert set(router.READ_ENGINE.values()) == {"opus", "sonnet"}

def test_extract_plan_table():
    assert router.extract_plan("LAB_REPORT") == ("gflash", "sonnet")
    for c in ("DISCHARGE_SUMMARY", "PRESCRIPTION", "CLINICAL_NOTES", "RADIOLOGY_REPORT", "DIAGNOSTIC_REPORT"):
        assert router.extract_plan(c) == ("sonnet", None)
    assert router.extract_plan("CONSENT_FORM") == ("sonnet", None)      # identity block only
    assert router.extract_plan("BLANK") is None and not router.reads("BLANK")

def test_resolve_class():
    assert router.resolve_class("PRESCRIPTION") == "PRESCRIPTION"
    assert router.resolve_class("LAB_HEMATOLOGY") == "LAB_REPORT"
    assert router.resolve_class("MRI_REPORT") == "RADIOLOGY_REPORT"
    assert router.resolve_class("ECG_TRACING") == "DIAGNOSTIC_REPORT"
    assert router.resolve_class("DISCHARGE_SUMMARY") == "DISCHARGE_SUMMARY"
    assert router.resolve_class("PROGRESS_NOTE", None) in ("CLINICAL_NOTES", "OTHER")
    assert router.resolve_class("SOME_FORM", l1="LAB_REPORT") == "LAB_REPORT"
    assert router.resolve_class("NOT_A_CODE") == "OTHER"

def test_every_catalogue_code_resolves():
    for r in csv.DictReader(open(router.CAT, encoding="utf-8")):
        assert isinstance(router.resolve_class(r["form_code"]), str)

def test_label_hint():
    assert router.label_hints("HANDWRITTEN_NOTE_UNTITLED") == {"handwritten": True}
    assert router.label_hints("LAB_HEMATOLOGY") == {}

def test_every_extracted_class_has_schema_and_required():
    for c in router.EXTRACT_PLAN:
        assert c in schemas.CLASS_FIELDS and schemas.required(c)
