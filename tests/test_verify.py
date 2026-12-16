"""Tests for cycle.verify: verified labels from independent sources only. No network, no real data."""
import json, os, sys, tempfile
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "medgemma"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cycle import verify as VF, exclusion as XL
from test_cycle_hygiene import fake_rcr, pid, wj, SHA
V = ["CONSENT_HOSPITALIZATION", "DISCHARGE_SUMMARY", "BLANK_OR_STRUCK_THROUGH", "UNSURE", "ADMISSION_SLIP", "NURSING_CHART"]
def tmp(name, rows):
    d = tempfile.mkdtemp(); p = os.path.join(d, name); wj(p, rows); return p

def test_form_sources_and_teacher_left_out():
    R = fake_rcr([pid(900)])
    pipe = tmp("p.jsonl", [dict(id=pid(1, 0), form_code="DISCHARGE_SUMMARY", decided_by="title_rule:exact", title_text="DISCHARGE SUMMARY", doc_id="d1"),
                           dict(id=pid(1, 1), form_code="NURSING_CHART", decided_by="panel_majority", doc_id="d1"),        # untitled page 2 of a titled discharge summary
                           dict(id=pid(2, 0), form_code="ADMISSION_SLIP", decided_by="panel_unanimous", agreement=1.0),     # teacher only
                           dict(id=pid(900, 3), form_code="ADMISSION_SLIP", decided_by="title_rule"),                      # page of a blind file
                           dict(id=pid(3, 0), form_code="CONSENT_HOSPITALIZATION", decided_by="title_rule", doc_id="d3"),
                           dict(id=pid(3, 1), form_code="CONSENT_HOSPITALIZATION", decided_by="panel", doc_id="d3"),
                           dict(id=pid(3, 2), form_code="ADMISSION_SLIP", decided_by="title_rule", doc_id="d3"),          # two titled forms in one doc: no continuation
                           dict(id=pid(3, 3), form_code="ADMISSION_SLIP", decided_by="panel", doc_id="d3")])
    rows, S = VF.verify_form([pipe], vocab=V, rcr=R)
    assert rows[pid(1, 1)]["form_code"] == "DISCHARGE_SUMMARY" and rows[pid(1, 1)]["verified_by"] == "continuation" and rows[pid(1, 1)]["teacher_form"] == "NURSING_CHART"
    assert pid(2, 0) not in rows and pid(900, 3) not in rows and pid(3, 1) not in rows and pid(3, 3) not in rows
    assert S["disagree_with_teacher"] == {"continuation": 1} and S["rejected"]["excluded_blind_page_or_file"] == 1
    rows2, S2 = VF.verify_form([pipe], vocab=V, rcr=R, allow_teacher=True)
    assert rows2[pid(2, 0)]["verified_by"] == "teacher" and rows2[pid(1, 1)]["verified_by"] == "continuation"

def test_review_wins_and_blank_needs_ink_and_votes():
    R = fake_rcr([pid(900)])
    pipe = tmp("p.jsonl", [dict(id=pid(1, 0), form_code="DISCHARGE_SUMMARY", decided_by="title_rule"), dict(id=pid(4, 0), form_code="UNSURE", decided_by="panel"), dict(id=pid(5, 0), form_code="UNSURE", decided_by="panel")])
    rev = tmp("r.jsonl", [dict(action="form", sha256=SHA(1), page=1, form_code="ADMISSION_SLIP", ts="2026-12-14T10:00")])
    v1 = tmp("v1.jsonl", [dict(id=pid(4, 0), blank=True), dict(id=pid(5, 0), blank=True)]); v2 = tmp("v2.jsonl", [dict(id=pid(4, 0), blank=True), dict(id=pid(5, 0), struck=True)])
    ink = tmp("ink.jsonl", [dict(id=pid(4, 0), ink=0.001), dict(id=pid(5, 0), ink=0.08)])
    rows, S = VF.verify_form([pipe], review=[rev], ink=ink, blank_run_files=[v1, v2], vocab=V, rcr=R)
    assert rows[pid(1, 0)]["form_code"] == "ADMISSION_SLIP" and rows[pid(1, 0)]["verified_by"] == "review"
    assert rows[pid(4, 0)]["blank"] is True and rows[pid(4, 0)]["verified_by"] == "ink"
    assert pid(5, 0) not in rows and S["rejected"]["blank_vote_ink_disagrees"] == 1

def kx():
    return VF.KX([dict(uhid="UHID-0012345", patient_name="Lakshmi Devi R", gender="Female", dob="1961-03-02")],
                 [dict(uhid="UHID-0012345", encounter_id="IP/24/00777", admission_date_time="2024-05-01 10:12:00", discharge_date_time="2024-05-06 12:00:00")])
def test_identity_verified_only_against_kx():
    k = kx()
    v = VF.verify_identity(dict(uhid="UHID 0012345", name="Mrs. Laxmi Devi", sex="F", age="63 Y", ip_number="IP-24-00777", admission_date="01/05/2024", discharge_date="07/05/2024"), k)
    assert v["uhid"]["verified_by"] == v["name"]["verified_by"] == v["sex"]["verified_by"] == v["ip_number"]["verified_by"] == v["admission_date"]["verified_by"] == "kx"
    assert v["age"]["verified_by"] == "kx" and v["discharge_date"]["verified_by"] is None and v["discharge_date"]["why"] == "date_disagrees"
    w = VF.verify_identity(dict(uhid="UHID-0012345", name="Ramesh Kumar", sex="M"), k)
    assert w["uhid"]["verified_by"] is None and w["uhid"]["why"] == "name_disagrees" and w["sex"]["why"] == "uhid_unverified"
    assert VF.verify_identity(dict(uhid="UHID-9999999", name="Lakshmi Devi"), k)["uhid"]["why"] == "uhid_not_in_kx"

def test_reads_text_agreement_terms_and_beats_teacher():
    R = fake_rcr([pid(900)]); d = tempfile.mkdtemp()
    ddi = os.path.join(d, "ddi.txt"); open(ddi, "w").write("paracetamol\nmetformin\n"); labs = os.path.join(d, "labs.jsonl"); wj(labs, [dict(name="haemoglobin", aliases=["hb"])])
    reads = tmp("reads.jsonl", [
        dict(id=pid(1, 0), engine="claude-opus-5-5", transcription="Pt admitted with fever. Tab Paracetamol 650 mg TDS.", identity=dict(uhid="UHID-0012345", name="Lakshmi Devi", ip_number="IP/24/00777", admission_date="01-05-2024"),
             fields=dict(medicines=[dict(name="Tab. Paracetamol 650mg"), dict(name="Zorbitol")], labs=["Hb"])),
        dict(id=pid(1, 0), engine="claude-sonnet-5-5", transcription="Pt admitted with fever. Tab Paracetamol 650 mg TDS ", identity=dict(uhid="UHID-0012345", name="Lakshmi Devi", ip_number="IP/24/00777", admission_date="10-05-2024")),
        dict(id=pid(2, 0), engine="claude-opus-5-5", transcription="ಜ್ವರ ಇದೆ ಎಂದು ದಾಖಲಾಗಿದ್ದಾರೆ"), dict(id=pid(2, 0), engine="claude-sonnet-5-5", transcription="ಜ್ವರ ಇದ ಎಂದ ದಾಖಲಾಗದಾರೆ"),
        dict(id=pid(900, 1), engine="claude-opus-5-5", transcription="x")])
    rows, S = VF.verify_reads([reads], kx(), VF.load_vocab(ddi), VF.load_vocab(labs), rcr=R)
    r = rows[pid(1, 0)]
    assert r["text_verified_by"] == "two_teacher" and r["identity"]["admission_date"]["value"] == "01-05-2024"
    assert S["verified_beats_teacher"] == {"admission_date:beats_sonnet": 1}
    assert [m["value"] for m in r["medicines"]] == ["Tab. Paracetamol 650mg"] and [l["value"] for l in r["labs"]] == ["Hb"]
    assert pid(2, 0) not in rows and S["counts"]["text_teachers_disagree_dropped"] == 1 and pid(900, 1) not in rows

def test_cls_set_masked_rows_follow_the_file_split_and_never_leak(tmp_path):
    from PIL import Image
    R = fake_rcr([pid(900)]); img = tmp_path / "imgs"; img.mkdir()
    ver = [dict(id=pid(i, 0), form_code="ADMISSION_SLIP" if i % 2 else "DISCHARGE_SUMMARY", blank=False, title_text="t", verified_by="title_rule") for i in range(1, 80)]
    for r in ver[:10]: Image.new("RGB", (100, 140), (0, 0, 0)).save(img / (r["id"] + ".jpg"))
    m = VF.masked_rows(ver, str(img), str(tmp_path / "masked"), rcr=R)
    assert len(m) == 10 and all(r["verified_by"] == "title_masked" and r["title_text"] is None for r in m)
    im = Image.open(tmp_path / "masked" / (m[0]["id"] + ".jpg")).convert("L"); assert im.getpixel((50, 5)) > 240 and im.getpixel((50, 100)) < 20      # title band blanked, body kept
    tr, va, S = VF.cls_set(ver, m, img_dir="i", masked_img_dir="mk", rcr=R, vocab=V)
    vf = {r["file"] for r in va if r["source"] != "title_masked"}
    assert all((r["file"] in vf) == (r in va) for r in tr + va if r["source"] == "title_masked") and S["title_masked_rows"] == 10
    with pytest.raises(AssertionError): VF.cls_set(ver + [dict(id=pid(900, 2), form_code="ADMISSION_SLIP", blank=False, title_text="t", verified_by="title_rule")], rcr=R, vocab=V)

def test_compare_to_key_counts_disagreements():
    S, ex = VF.compare_to_key({pid(1): dict(form_code="A", verified_by="title_rule"), pid(2): dict(form_code="B", verified_by="continuation"), pid(3): dict(form_code="C", verified_by="review")}, {pid(1): "A", pid(2): "X"})
    assert S["pages"] == 2 and S["disagree"] == 1 and ex[0]["verified_by"] == "continuation"


def test_norm_read_identity_teach_format():
    from cycle import verify as V
    r = V.norm_read_identity({"uhid": "97866", "patient_name": "A B", "age_sex": "58 Y Female", "hospital": "x", "document_date": "2025-10-02"})
    assert r == {"uhid": "UHID97866", "name": "A B", "sex": "Female"}
    assert V.norm_read_identity({"uhid": "AH2122/000447"})["uhid"] == "AH2122/000447"

def test_titled_but_blank_page_is_not_emitted_as_filled():
    R = fake_rcr([pid(900)])
    pipe = tmp("p.jsonl", [dict(id=pid(1, 0), form_code="DISCHARGE_SUMMARY", decided_by="title_rule:exact", blank=True, doc_id="d1"),
                           dict(id=pid(1, 1), form_code="NURSING_CHART", decided_by="panel", blank=True, doc_id="d1"),
                           dict(id=pid(2, 0), form_code="ADMISSION_SLIP", decided_by="title_rule", blank=False, doc_id="d2"),
                           dict(id=pid(3, 0), form_code="ADMISSION_SLIP", decided_by="title_rule", blank=True, doc_id="d3")])
    ink = tmp("ink.jsonl", [dict(id=pid(3, 0), ink=0.0)])
    v1 = tmp("v1.jsonl", [dict(id=pid(3, 0), blank=True)]); v2 = tmp("v2.jsonl", [dict(id=pid(3, 0), blank=True)])
    rows, S = VF.verify_form([pipe], ink=ink, blank_run_files=[v1, v2], vocab=V, rcr=R)
    assert pid(1, 0) not in rows and pid(1, 1) not in rows and S["rejected"]["title_rule_blank_unverified"] == 2
    assert rows[pid(2, 0)]["blank"] is False and rows[pid(2, 0)]["verified_by"] == "title_rule"
    assert rows[pid(3, 0)]["form_code"] == "BLANK_OR_STRUCK_THROUGH" and rows[pid(3, 0)]["blank"] is True and rows[pid(3, 0)]["verified_by"] == "ink"

def test_title_row_coded_blank_without_blank_field_is_not_emitted_as_filled():
    R = fake_rcr([pid(900)])
    pipe = tmp("p2.jsonl", [dict(id=pid(5, 0), form_code="BLANK_OR_STRUCK_THROUGH", decided_by="title_rule:exact", doc_id="d5"),
                            dict(id=pid(6, 0), form_code="ADMISSION_SLIP", decided_by="title_rule", doc_id="d6")])
    rows, S = VF.verify_form([pipe], vocab=V, rcr=R)
    assert pid(5, 0) not in rows and S["rejected"]["title_rule_blank_unverified"] == 1
    assert rows[pid(6, 0)]["blank"] is False
