import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "classifier"))
from segment import segment, title_form

def P(n, c, t="", b=None): return {"page": n, "cls": c, "printed_title": t, "blank": b}
def rng(s): return [(x["start_page"], x["end_page"], x["cls"]) for x in s]

def test_single_class_one_segment():
    assert rng(segment([P(1, "LAB"), P(2, "LAB"), P(3, "LAB")])) == [(1, 3, "LAB")]

def test_class_change():
    assert rng(segment([P(1, "A"), P(2, "A"), P(3, "B")])) == [(1, 2, "A"), (3, 3, "B")]

def test_blank_never_starts_and_attaches():
    s = segment([P(1, "A"), P(2, "B", b=True), P(3, "B"), P(4, "A")])
    assert rng(s) == [(1, 2, "A"), (3, 3, "B"), (4, 4, "A")]

def test_leading_blank_joins_first_doc():
    assert rng(segment([P(1, None, b=True), P(2, "A")])) == [(1, 2, "A")]

def test_all_blank():
    assert rng(segment([P(1, None, b=True)])) == [(1, 1, None)]

def test_unsorted_input():
    assert rng(segment([P(3, "B"), P(1, "A"), P(2, "A")])) == [(1, 2, "A"), (3, 3, "B")]

def test_empty():
    assert segment([]) == []

def test_repeat_title_second_consent():
    code = "CONSENT_PROCEDURE_TREATMENT"
    t = _first_title(code)
    s = segment([P(1, code, t), P(2, code), P(3, code, t), P(4, code)], title_split=True)
    assert rng(s) == [(1, 2, code), (3, 4, code)] and s[1]["reason"] == "repeat_title"

def test_title_of_other_form_does_not_split_same_class():
    t = _first_title("CONSENT_PROCEDURE_TREATMENT")
    assert len(segment([P(1, "X"), P(2, "X", t)])) == 1

def test_title_split_off():
    code = "CONSENT_PROCEDURE_TREATMENT"; t = _first_title(code)
    assert len(segment([P(1, code, t), P(2, code, t)], title_split=False)) == 1

def test_not_a_form_title_ignored():
    assert title_form("EVEN HOSPITALS") is None

def _first_title(code):
    import csv
    for r in csv.DictReader(open(os.path.join(os.path.dirname(__file__), "..", "taxonomy", "form_catalogue.csv"), encoding="utf-8")):
        if r["form_code"] == code:
            return r["title_variants"].split("|")[0].strip()

import pytest

def test_blank_class_without_flag_attaches():
    assert rng(segment([P(1, "A"), P(2, "BLANK"), P(3, "A")])) == [(1, 3, "A")]

def test_blank_class_leading():
    assert rng(segment([P(1, "BLANK"), P(2, "A")])) == [(1, 2, "A")]

def test_duplicate_pages_rejected():
    with pytest.raises(ValueError):
        segment([P(1, "A"), P(1, "B")])

def test_missing_page_rejected():
    with pytest.raises(ValueError):
        segment([{"cls": "A"}])

def test_none_cls_pages():
    assert rng(segment([P(1, None), P(2, None), P(3, "A")])) == [(1, 2, None), (3, 3, "A")]

def test_repeat_title_l1_vocabulary():
    # L1 class LAB_REPORT vs catalogue form LAB_BIOCHEMISTRY (pulse class LAB_REPORTS)
    t = _first_title("LAB_BIOCHEMISTRY")
    s = segment([P(1, "LAB_REPORT", t), P(2, "LAB_REPORT"), P(3, "LAB_REPORT", t)], title_split=True)
    assert rng(s) == [(1, 2, "LAB_REPORT"), (3, 3, "LAB_REPORT")]
