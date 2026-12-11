from classifier.bench_docsapi import score as S
from classifier.bench_docsapi.common import EVEN2L1, parse_json
from classifier.bench_docsapi.classify import go_prompt
import os, pytest

def test_f1_and_pairs():
    assert S.f1(["Hemoglobin", "WBC"], ["hemoglobin", "wbc"]) == 1.0
    assert S.f1([], []) is None and S.f1(["a"], []) == 0.0
    assert S.pair_f1(["Hb=12.3"], ["hb=12.3"]) == 1.0 and S.pair_f1(["Hb=12.3"], ["hb=13"]) == 0

def test_names_dates_uhid():
    assert S.name_ok("Ravi Kumar", "KUMAR RAVI") and S.name_ok(None, "") and not S.name_ok("A B", "")
    assert S.norm_date("03/04/2025") == "2025-04-03" and S.norm_date("junk") is None
    assert S.alnum("EH-0012/3") == "EH00123"

def test_mapping_targets_exist():
    import csv
    l1 = {r["l1_class"] for r in csv.DictReader(open("taxonomy/even_document_lexicon_l1.csv"))}
    assert set(EVEN2L1.values()) <= l1

def test_parse_json():
    assert parse_json('x {"a": 1} y') == {"a": 1} and parse_json("no") is None

@pytest.mark.skipif(not os.path.exists(os.path.expanduser("~/docsapi_src")), reason="Even source copy not on this host")
def test_go_prompt_read_from_source():
    assert "DIAGNOSTIC_REPORT" in go_prompt()
