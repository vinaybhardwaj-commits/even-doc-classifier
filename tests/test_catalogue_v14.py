"""Catalogue v1.4: EHBR hospital-scoped title variants and new forms, v1.3.1 untouched."""
import csv, hashlib, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "classifier"))
import catalogue_v14 as c14
from title_map import load_title_map, hospital_variants, norm, CAT_CSV, CAT_CSV_V14, HOSPITAL_COL

V131_SHA256 = "2a358a3467e31717f14c7d64a20cbfe6d457d59347d6f3750ed2e63d6704b22c"
rows = lambda p: list(csv.DictReader(open(p)))


def test_v131_file_unchanged():
    assert hashlib.sha256(open(CAT_CSV, "rb").read()).hexdigest() == V131_SHA256
    r = rows(CAT_CSV)
    assert len(r) == 154 and HOSPITAL_COL not in r[0]


def test_v14_is_v131_plus_new_forms():
    old, new = rows(CAT_CSV), rows(CAT_CSV_V14)
    assert len(new) == len(old) + len(c14.NEW_FORMS)
    for o, n in zip(old, new):  # existing rows keep every v1.3.1 field; only the hospital column is added
        assert {k: n[k] for k in o} == o
    assert {r["form_code"] for r in new[len(old):]} == set(c14.NEW_FORMS)
    assert len({r["form_code"] for r in new}) == len(new)


def test_build_reproduces_committed_v14():
    fields, cat, *_ = c14.build()
    assert fields == list(rows(CAT_CSV_V14)[0].keys())
    assert [{k: r.get(k, "") for k in fields} for r in cat] == rows(CAT_CSV_V14)


def test_without_hospital_v14_map_equals_v131():
    assert load_title_map(CAT_CSV_V14) == load_title_map(CAT_CSV)
    assert load_title_map(CAT_CSV_V14, hospital="EHRC") == load_title_map(CAT_CSV)


def test_ehbr_variants_resolve():
    m = load_title_map(CAT_CSV_V14, hospital="EHBR")
    assert m["NURSES PROGRESS CHART"] == "NURSES_PROGRESS_NOTES"
    assert m["INTAKE AND OUTPUT CHART"] == "INTAKE_OUTPUT_CHART"
    assert m["IN-PATIENT RECORD"] == "FACESHEET"
    assert m["INITIAL ASSESSMENT NURSING"] == "NURSING_INITIAL_ASSESSMENT"
    assert m["PROCEDURE NOTES:"] == "OPERATIVE_NOTE_HANDWRITTEN"   # colon inside the title survives parsing
    assert m["FINAL REPORT"] == "NOT_A_FORM_TITLE"
    assert m[norm("  nurses   progress chart ")] == "NURSES_PROGRESS_NOTES"
    assert load_title_map(CAT_CSV_V14, hospital=" ehbr ") == m
    assert "NURSES PROGRESS CHART" not in load_title_map(CAT_CSV_V14)


def test_global_variants_still_resolve_for_ehbr():
    g, m = load_title_map(CAT_CSV), load_title_map(CAT_CSV_V14, hospital="EHBR")
    assert all(m[t] == c for t, c in g.items())


def test_hospital_variant_wins_over_global_of_same_text():
    rs = [{"form_code": "A", "title_variants": "SAME TITLE", HOSPITAL_COL: ""},
          {"form_code": "B", "title_variants": "", HOSPITAL_COL: "EHBR:SAME TITLE | XYZ:OTHER"}]
    assert load_title_map(rows=rs)["SAME TITLE"] == "A"
    assert load_title_map(rows=rs, hospital="EHBR") == {"SAME TITLE": "B"}
    assert load_title_map(rows=rs, hospital="XYZ") == {"SAME TITLE": "A", "OTHER": "B"}


def test_hospital_variants_parsing():
    assert hospital_variants({HOSPITAL_COL: "ehbr:A: B | :X | NOCOLON | EHBR: "}) == [("EHBR", "A: B")]
    assert hospital_variants({}) == []


def test_agreed_and_tiebreak_decisions_enter_v14():
    m = load_title_map(CAT_CSV_V14, hospital="EHBR")
    dec = rows(c14.DECISIONS)
    assert all(d["hospital"] == "EHBR" for d in dec)
    assert {d["decided_by"] for d in dec} == {"opus+gemini", "fable_tiebreak"}
    for d in dec:
        if d["agree"] == "yes":
            assert d["decided_by"] == "opus+gemini" and (d["final_decision"], d["final_form_code"]) == (d["decision"], d["form_code"])
        else:
            assert d["decided_by"] == "fable_tiebreak" and d["final_decision"] == d["tiebreak_decision"]
        want = "NOT_A_FORM_TITLE" if d["final_decision"] == "not_a_title" else d["final_form_code"]
        assert m[norm(d["title"])] == want
    assert sum(d["decided_by"] == "fable_tiebreak" for d in dec) == 12
    assert m["DOCTOR'S ORDERS"] == "PROGRESS_NOTE"
    assert m["SURGERY / PROCEDURE CHART"] == "EQUIPMENT_USAGE_LOG"
    assert m["ANAESTHESIA RECORD"] == "NOT_A_FORM_TITLE"
    assert m["VULNERABLE PATIENT"] == "NURSING_INITIAL_ASSESSMENT"


def test_disagreement_without_tiebreak_is_refused(tmp_path):
    dec = rows(c14.DECISIONS); f = list(dec[0].keys())
    bad = next(d for d in dec if d["decided_by"] == "fable_tiebreak"); bad["decided_by"] = ""
    p = tmp_path / "d.csv"; w = csv.DictWriter(open(p, "w", newline=""), fieldnames=f); w.writeheader(); w.writerows(dec)
    try: c14.build(decisions=str(p)); assert False, "should refuse"
    except ValueError: pass


def test_new_forms_are_well_formed():
    cat = rows(CAT_CSV_V14); old = rows(CAT_CSV)
    fams, pcs = {r["family"] for r in old}, {r["pulse_class"] for r in old}
    for r in cat:
        if r["form_code"] in c14.NEW_FORMS:
            assert r["family"] in fams and r["pulse_class"] in pcs
            assert r["title_variants"] == "" and hospital_variants(r) and all(h == "EHBR" for h, _ in hospital_variants(r))


def test_no_identifier_like_digit_runs():
    for p in (CAT_CSV_V14, c14.DECISIONS, c14.LOG):
        assert not re.search(r"\d{6,}", open(p).read()), p


def test_ehbr_only_variants_never_fire_for_ehrc():
    """Merged with the pipeline's `hospitals` column: EHBR-scoped variants stay out of EHRC (and of no-hospital) maps; EHRC == v1.3.1 exactly."""
    g, ehrc, ehbr = load_title_map(CAT_CSV), load_title_map(CAT_CSV_V14, hospital="EHRC"), load_title_map(CAT_CSV_V14, hospital="EHBR")
    assert ehrc == g and load_title_map(CAT_CSV_V14, hospital="ehrc") == g and load_title_map(CAT_CSV_V14) == g
    extra = {k for k in ehbr if ehbr[k] != g.get(k)}
    assert extra, "v1.4 must add EHBR-only variants"
    for k in extra: assert ehrc.get(k) == g.get(k)
    rs = [{"form_code": "A", "title_variants": "SAME", "hospital_title_variants": "EHBR:ONLY BR", "hospitals": ""},
          {"form_code": "B", "title_variants": "BRFORM", "hospital_title_variants": "", "hospitals": "EHBR"}]
    assert load_title_map(rows=rs, hospital="EHRC") == {"SAME": "A"}
    assert load_title_map(rows=rs, hospital="EHBR") == {"SAME": "A", "ONLY BR": "A", "BRFORM": "B"}
