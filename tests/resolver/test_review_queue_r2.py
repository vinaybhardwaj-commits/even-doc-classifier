"""Round 2: split files through Path A+B, one source of truth for part ranges, decision hospital, whole-file rejection on parts."""
import csv, json
from helpers import *
from classifier.review import decisions as D, records as R
from classifier.resolver import config as C, folder_anchor as FA
from test_review_queue import dec, pg, MIXED, pgrow, run


def _write(path, rows):
    open(path, "w").write("".join(json.dumps(r) + "\n" for r in rows))


def ab(tmp_path, decisions, row, folder="AH5002", pages_rows=None, hospital="EHRC", a_decisions=None):
    """Path A (ladder, with decisions) then folder_anchor.main (Path B + combine + decisions): -> {file: final record}."""
    ds = tmp_path / "dec"; ds.mkdir(exist_ok=True)
    (ds / "d.jsonl").write_text("".join(json.dumps(d) + "\n" for d in decisions))
    ov = D.Overrides(decisions, hospital)
    n = max([p["page"] for p in pages_rows or []] + [0]) or None
    recs_a, _ = L.Resolver(reg(), C.load(), overrides=ov).resolve([{"file": f"{folder}/f.pdf", "batch": folder, "row": row, "n_pages": n}])
    _write(tmp_path / "a.jsonl", recs_a)
    _write(tmp_path / "files.jsonl", [{"file": f"{folder}/f.pdf", "sha256": row["sha256"], "batch": folder}])
    _write(tmp_path / "id.jsonl", [row]); _write(tmp_path / "pages.jsonl", pages_rows or [])
    with open(tmp_path / "reg.csv", "w", newline="") as f:
        w = csv.DictWriter(f, list(registry_rows()[0])); w.writeheader(); w.writerows(registry_rows())
    FA.main(["--files", str(tmp_path / "files.jsonl"), "--identity", str(tmp_path / "id.jsonl"), "--registry", str(tmp_path / "reg.csv"), "--results-a", str(tmp_path / "a.jsonl"),
             "--out-dir", str(tmp_path / "out"), "--pages", str(tmp_path / "pages.jsonl"), "--decisions", str(ds), "--hospital", hospital, "--top-folder"])
    return {r["file"]: r for r in map(json.loads, open(tmp_path / "out" / "results_ab.jsonl"))}


MIX_AH = idrow(sha="m", uhid="AH5002", name="Sample Beta", age_sex="33/F", pages=[pg(1, "AH5002", "Sample Beta", "33/F"), pg(2, "AH5002", "Sample Beta", "33/F"), pg(3, "UHID-100001", "Ramesh Kumar")])


def test_blocker_split_part_is_checked_against_path_b_with_its_own_pages(tmp_path):
    ds = [dec("split", sha="m", split_at=3)]
    f = ab(tmp_path, ds, MIX_AH)
    assert "AH5002/f.pdf" not in f                                       # B never judges (or files) the whole file after a split
    p12, p3 = f["AH5002/f.pdf#p1-2"], f["AH5002/f.pdf#p3-3"]
    assert p12["sha256"] == "m" and p12["part"] == "p1-2" and p3["part"] == "p3-3"
    assert p3["status"] != "linked" or p3["individual_id"] != "i6"       # page 3 is another registered patient: never filed to the folder patient
    assert p3["status"] != "linked" or p3["individual_id"] == "i1"


def test_blocker_human_part_decisions_apply_after_ab_combine(tmp_path):
    ds = [dec("split", sha="m", split_at=3), dec("link", sha="m", part="p3-3", individual_id="i2", t="2026-12-12T10:02:00.000000Z")]
    f = ab(tmp_path, ds, MIX_AH)
    assert f["AH5002/f.pdf#p3-3"]["individual_id"] == "i2" and f["AH5002/f.pdf#p3-3"]["link_method"] == "human_review"
    assert f["AH5002/f.pdf#p1-2"].get("link_method") != "human_review"


def test_blocker_unsplit_whole_file_decisions_still_apply(tmp_path):
    f = ab(tmp_path, [dec("link", sha="m", individual_id="i3")], MIX_AH)
    assert f["AH5002/f.pdf"]["individual_id"] == "i3"


# ---- one source of truth for part ranges ----
def test_part_ranges_one_function_for_ladder_records_and_pathb(tmp_path):
    # identity reads only cover pages 1-3 but the pages table says the file has 6 pages: part "p3-6", never "p3-3"
    row = idrow(sha="m", pages=[pg(1, "UHID-100001", "Ramesh Kumar"), pg(3, "UHID-200002", "Lakshmi Devi", "60/F")])
    pages_rows = [pgrow("m", n) for n in range(1, 7)]
    ds = [dec("split", sha="m", split_at=3)]
    ov = D.Overrides(ds)
    recs_a, _ = L.Resolver(reg(), C.load(), overrides=ov).resolve([{"file": "f", "batch": "b", "row": row, "n_pages": 6}])
    assert sorted(r["file"] for r in recs_a) == ["f#p1-2", "f#p3-6"]
    files = [{"file": "f", "sha256": "m", "rel": "b/f"}]
    keys = [r["key"] for r in R.build_records([], files, pages_rows, {"m": row}, reg(), "EHRC", "B", C.load(), overrides=ov)]
    assert keys == ["m#p1-2", "m#p3-6"]
    _, _, parts = FA.expand_parts([{"file": "f", "sha256": "m", "batch": "b"}], {"m": row}, ov, {"m": 6})
    assert sorted(v[1] for v in parts.values()) == ["p1-2", "p3-6"]


def test_part_decision_from_the_screen_key_applies_in_the_ladder():
    row = idrow(sha="m", pages=[pg(1, "UHID-100001", "Ramesh Kumar")])
    ds = [dec("split", sha="m", split_at=3), dec("link", sha="m", part="p3-6", individual_id="i7")]
    recs, _ = L.Resolver(reg(), C.load(), overrides=D.Overrides(ds)).resolve([{"file": "f", "batch": "b", "row": row, "n_pages": 6}])
    r = {x["file"]: x for x in recs}["f#p3-6"]
    assert r["individual_id"] == "i7" and r["link_method"] == "human_review"


# ---- hospital ----
def test_decision_for_another_hospital_is_ignored():
    d = dec("link", individual_id="i2"); d["hospital"] = "EHBR"
    row = idrow(name="Totally Different")
    ov = D.Overrides([d], "EHRC")
    assert not ov and L.Resolver(reg(), C.load(), overrides=ov).resolve([{"file": "f", "batch": "b", "row": row}])[0][0]["status"] == "unresolved"
    assert D.Overrides([d], "EHBR").link("s")["individual_id"] == "i2"
    d2 = dict(d); d2.pop("hospital")
    assert not D.Overrides([d2], "EHRC")                                # a decision with no hospital cannot be placed: ignored


def test_hospital_filter_in_path_b_combine(tmp_path):
    d = dec("link", sha="m", individual_id="i3"); d["hospital"] = "EHBR"
    f = ab(tmp_path, [d], MIX_AH, hospital="EHRC")
    assert f["AH5002/f.pdf"].get("link_method") != "human_review"


# ---- whole-file not_patient carries to parts ----
def test_whole_file_not_patient_applies_to_parts():
    ds = [dec("split", sha="m", split_at=3), dec("not_patient", sha="m", individual_id="i1")]
    ov = D.Overrides(ds)
    assert ov.rejected("m#p1-2") == {"i1"} and ov.rejected("m#p3-3") == {"i1"} and ov.rejected("other#p1-2") == set()
    recs = run([("f", "b", MIXED)], ds)
    assert recs["f#p1-2"]["status"] == "unresolved" and "human:not_this_patient" in recs["f#p1-2"]["reasons"]
    assert recs["f#p3-3"]["individual_id"] == "i2"                      # only i1 was rejected
    rec = R.build_records([], [{"file": "f", "sha256": "m"}], [pgrow("m", n) for n in (1, 2, 3)], {"m": MIXED}, reg(), "EHRC", "B", C.load(), overrides=ov)
    assert all(c["individual_id"] != "i1" for r in rec for c in r["candidates"])
