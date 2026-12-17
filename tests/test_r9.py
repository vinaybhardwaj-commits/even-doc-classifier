import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "medgemma"))
from cycle import r9_build as B, r9_score as S, r9_inputs as I

def test_continuation_kept_only_when_page_label_agrees():
    rows = [dict(id="a_0001", form_code="X", verified_by="continuation", teacher_form="X"), dict(id="a_0002", form_code="X", verified_by="continuation", teacher_form="Y"),
            dict(id="a_0003", form_code="BLANK_OR_STRUCK_THROUGH", verified_by="continuation", teacher_form="BLANK_OR_STRUCK_THROUGH"), dict(id="b_0001", form_code="Z", verified_by="title_rule", teacher_form="Q")]
    k, s = B.keep_verified(rows)
    assert [r["id"] for r in k] == ["a_0001", "b_0001"] and s["continuation_dropped_page_label_differs"] == 2 and s["continuation_kept"] == 1

def test_segments_pages_are_zero_based_ids(tmp_path):
    m = tmp_path / "m.jsonl"; m.write_text(json.dumps(dict(doc_id="abc:2-3", sha256="abc", first_page=2, last_page=3, hospital="EHRC")) + "\n")
    assert [r["id"] for r in I.segments([str(m)])] == ["abc_0001", "abc_0002"]

def test_threshold_makes_low_confidence_unsure_and_keeps_confident():
    cal = {f"f{i}_0000": dict(id=f"f{i}_0000", form_code="A", conf_seq=0.99 if i < 40 else 0.4, title_text="T") for i in range(60)}
    truth = {i: ("A" if int(i[1:].split("_")[0]) < 40 else "B") for i in cal}
    T = S.fit(cal, truth); out = S.apply(cal, T)
    assert all(out[i]["form_code"] == "A" for i in cal if int(i[1:].split("_")[0]) < 40)
    assert all(out[i]["form_code"] == "UNSURE" for i in cal if int(i[1:].split("_")[0]) >= 40)

def test_unreachable_group_is_always_unsure():
    cal = {f"f{i}_0000": dict(id=f"f{i}_0000", form_code="A", conf_seq=0.5 + i / 200, title_text=None) for i in range(40)}
    truth = {i: ("A" if k % 2 else "B") for k, i in enumerate(cal)}
    T = S.fit(cal, truth); assert T["groups"]["A"] == 1.01 and all(r["form_code"] == "UNSURE" for r in S.apply(cal, T).values())
