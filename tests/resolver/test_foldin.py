"""Fold-in of the 11 Dec linking scripts: issuer re-read, page-image R4/R5, name+date candidates, folder family, cap, sheet,
run-batch. Synthetic data only."""
import json, os
import pytest
from classifier.resolver import config as C, ladder as L, issuer as I, adjudicate_bedrock as AB, crosscheck_vertex as CV
from classifier.resolver.meter import Meter, CapReached
from classifier.resolver.stagecache import StageCache
from helpers import idrow, reg, RC, HOSP, registry_rows, visit_rows

BCFG = C.load_batch()


def run(rows, cfg=None, **hooks):
    recs, card = L.Resolver(reg(), cfg or BCFG, **hooks).resolve([{"file": f, "batch": b, "row": r} for f, b, r in rows])
    return {r["file"]: r for r in recs}


def pg(n, **k): return {"page": n, "uhid": "", "ip_number": "", "patient_name": "", "age_sex": "", "hospital": "", "document_date": "", **k}


# ---------------- issuer ----------------
def test_issuer_fields_only_even_numbers_become_uhid():
    p = {"page": 2, "numbers": [{"number": "55-1234", "label": "Lab No", "issuer": "other_institution", "institution": "City Lab"},
                                {"number": "UHID-100001", "label": "UHID", "issuer": "even", "institution": "Even Hospital"},
                                {"number": "IP-1234", "label": "IP No", "issuer": "even", "institution": "Even Hospital"}],
         "patient_name": "Ramesh Kumar", "age_sex": "45/M", "document_date": "2026-07-12", "is_relative_or_attender_name": False}
    f = I.fields_of(p)
    assert f["uhid"] == "UHID-100001" and f["ip_number"] == "IP-1234" and f["issuer"] == "even" and f["external_numbers"] == ["55-1234"]
    p2 = {"page": 1, "numbers": [{"number": "99887", "label": "MRN", "issuer": "other_institution", "institution": "City Hospital"}], "patient_name": "Anil", "is_relative_or_attender_name": True}
    f2 = I.fields_of(p2)
    assert "uhid" not in f2 and f2["issuer"] == "other_institution" and f2["patient_name"].startswith("C/O")


def test_issuer_reader_caches_and_offline(tmp_path):
    calls = []
    class Cl:
        def converse(self, **kw):
            calls.append(kw)
            return {"usage": {"inputTokens": 1000, "outputTokens": 100}, "output": {"message": {"content": [{"text": json.dumps({"pages": [{"page": 1, "numbers": [{"number": "UHID-100001", "label": "UHID", "issuer": "even", "institution": "Even"}], "patient_name": "Ramesh Kumar"}]})}]}}}
    m = Meter(5, str(tmp_path / "c.json")); cache = StageCache(str(tmp_path / "issuer.jsonl"))
    rr = I.make_issuer_reader(lambda sha, n: [b"x"], m, cache, client=Cl())
    got = rr({"row": {"sha256": "s1"}, "file": "a"}, [1])
    assert got[1]["uhid"] == "UHID-100001" and len(calls) == 1 and m.cost["usd"] > 0
    sysb = calls[0]["system"]
    assert sysb[0]["text"] == I.SYS_ISSUER and sysb[-1] == {"cachePoint": {"type": "default"}} and "temperature" not in calls[0]["inferenceConfig"]
    rr({"row": {"sha256": "s1"}, "file": "a"}, [1]); assert len(calls) == 1          # cached
    off = I.make_issuer_reader(None, m, StageCache(str(tmp_path / "issuer.jsonl")), offline=True)
    assert off({"row": {"sha256": "s1"}}, [1])[1]["uhid"] == "UHID-100001" and off({"row": {"sha256": "nope"}}, [1]) == {}


def test_r3_reads_pages_the_row_lacks_and_links():
    row = idrow(uhid="", name="", hospital="", sha="s1")
    seen = []
    def reread(f, pages): seen.append(pages); return {2: {"uhid": "UHID-100001", "patient_name": "Ramesh Kumar", "issuer": "even", "hospital": "Even Hospital"}}
    r = run([("a", "", row)], reread=reread)["a"]
    assert seen == [[1, 2, 3, 4, 5, 6]] and r["status"] == "linked" and r["rung"] == "R3"


# ---------------- R4 / R5 on page images ----------------
class FakeBedrock:
    def __init__(self, reply): self.reply, self.calls = reply, []
    def converse(self, **kw):
        self.calls.append(kw)
        return {"usage": {"inputTokens": 3000, "outputTokens": 50, "cacheReadInputTokens": 2000}, "output": {"message": {"content": [{"text": json.dumps(self.reply)}]}}}


def test_page_adjudicator_contract_and_cache(tmp_path):
    cl = FakeBedrock({"decision": "same", "candidate_uhid": "UHID-100001", "reason": "name and age agree"})
    m = Meter(5); co = StageCache(str(tmp_path / "opus.jsonl"))
    adj = AB.make_page_adjudicator(lambda sha, n: [b"img1", b"img2"], m, co, client=cl)
    cands = [{"id": "i1", "uhid": "UHID-100001", "names": ["Ramesh Kumar"], "gender": "M", "gender_raw": "Male", "age": 45.0, "age_raw": "45 Y,2 M",
              "visits": [{"type": "IP", "ip": "IP-1", "start": "2026-07-10", "end": "2026-07-14"}]}]
    out = adj({"document_dates": ["2026-07-12"]}, cands, ctx={"sha256": "s1", "file": "a"})
    assert out == {"verdict": "same", "candidate": "UHID-100001", "reason": "name and age agree"}
    k = cl.calls[0]
    assert k["system"][0]["text"] == AB.SYS_ADJ and k["system"][-1] == {"cachePoint": {"type": "default"}} and "temperature" not in k["inferenceConfig"]
    txt = k["messages"][0]["content"][-1]["text"]
    assert "Candidate 1: UHID UHID-100001; name Ramesh Kumar; sex Male; age 45 Y,2 M; Even admissions/visits: 2026-07-10..2026-07-14" in txt
    assert sum("image" in c for c in k["messages"][0]["content"]) == 2
    adj({"document_dates": []}, cands, ctx={"sha256": "s1"}); assert len(cl.calls) == 1


def test_name_date_candidate_reaches_r4_r5_and_links_only_when_both_agree():
    row = idrow(uhid="", name="Ramesh Kumar", age_sex="45/M", date="2026-07-12", sha="s1")
    calls = {"a": 0, "c": 0}
    def adj(e, c, ctx=None): calls["a"] += 1; return {"verdict": "same", "candidate": "UHID-100001", "reason": ""}
    def conf(e, c, ctx=None): calls["c"] += 1; return {"verdict": "same", "candidate": "UHID-100001", "reason": ""}
    r = run([("a", "", row)], adjudicate=adj, confirm=conf)["a"]
    assert r["status"] == "linked" and r["rung"] == "R4+R5" and calls == {"a": 1, "c": 1}
    # reviewed defaults keep name-only candidates away from R4
    r2 = run([("a", "", row)], cfg=C.load(), adjudicate=adj, confirm=conf)["a"]
    assert r2["status"] == "unresolved"
    # Gemini disagrees -> unresolved
    r3 = run([("a", "", row)], adjudicate=adj, confirm=lambda e, c, ctx=None: {"verdict": "cannot_tell", "candidate": ""})["a"]
    assert r3["status"] == "unresolved" and "needs_cross_confirm" in r3["reasons"]
    # name+date outside the +-7 day window: no candidate reaches R4
    r4 = run([("a", "", idrow(uhid="", name="Ramesh Kumar", age_sex="45/M", date="2026-09-12", sha="s1"))], adjudicate=adj, confirm=conf)["a"]
    assert r4["status"] == "unresolved"


def test_cap_reached_leaves_files_unresolved_and_is_visible():
    m = Meter(0.0)
    def adj(e, c, ctx=None): m.check(); return {"verdict": "same", "candidate": "UHID-100001"}
    row = idrow(uhid="", name="Ramesh Kumar", age_sex="45/M", date="2026-07-12", sha="s1")
    m.cost["usd"] = 1.0
    r = run([("a", "", row)], adjudicate=adj, confirm=adj)["a"]
    assert r["status"] == "unresolved" and r["rung_verdicts"]["R4"]["reason"] == "cap_reached"


# ---------------- folder family ----------------
def fam(extra, folder="F1", **kw):
    anchor = ("a", folder, idrow(sha="a"))                                  # page-linked to Ramesh Kumar (UHID-100001)
    return run([anchor, ("b", folder, extra)], **kw)


def test_family_links_blank_and_no_uhid_files():
    blank = {"sha256": "b", "pages": [pg(1)]}
    r = fam(blank)["b"]
    assert r["status"] == "linked" and r["rung"] == "FAMILY" and r["patient_uhid"] == "UHID-100001"
    assert fam(idrow(uhid="", name="", sha="b", date="2026-07-12"))["b"]["rung"] == "FAMILY"
    assert fam(blank, cfg=dict(BCFG, family=False))["b"]["status"] == "unresolved"


@pytest.mark.parametrize("row,why", [
    (idrow(uhid="UHID-555555", name="", sha="b"), "different_uhid_on_page"),
    (idrow(uhid="", name="Priya Rao", sha="b"), "different_name_on_page"),
    (idrow(uhid="", name="", sha="b", date="2026-01-02"), "date_outside_admissions"),
])
def test_family_contradictions_block(row, why):
    r = fam(row)["b"]
    assert r["status"] == "unresolved" and why in json.dumps(r["rung_verdicts"].get("FAMILY", {})) + json.dumps(r["rung_verdicts"].get("R2", {})) + json.dumps(r["reasons"]) or r["rung"] == "R6"
    assert r["rung"] != "FAMILY"


def test_family_misread_uhid_is_not_a_contradiction_but_a_registered_other_person_is():
    r = fam(idrow(uhid="UHID-100007", name="", sha="b"))["b"]        # 7/1 table edit of the folder patient's UHID, not registered: a misread
    assert r["rung"] == "FAMILY" and r["patient_uhid"] == "UHID-100001"
    r2 = fam(idrow(uhid="UHID-100081", name="Suresh Gowda", age_sex="50/M", sha="b"))["b"]    # registered to someone else: links to them, folder becomes mixed
    assert r2["patient_uhid"] == "UHID-100081" and r2["rung"] == "R1"
    r3 = fam(idrow(uhid="UHID-100007", name="Lakshmi Devi", sha="b"))["b"]    # misread-distance UHID but the page names another person
    assert r3["rung"] != "FAMILY"


def test_family_never_in_mixed_folder():
    rows = [("a", "F1", idrow(sha="a")), ("c", "F1", idrow(uhid="UHID-200002", name="Lakshmi Devi", age_sex="60/F", sha="c")), ("b", "F1", {"sha256": "b", "pages": [pg(1)]})]
    recs = run(rows)
    assert recs["b"]["status"] == "unresolved" and "mixed_folder" in recs["b"]["flags"]


def test_family_baby_page_not_linked_to_adult_folder_patient():
    r = fam(idrow(uhid="", name="Baby of Priya Rao", age_sex="", sha="b"))["b"]
    assert r["rung"] != "FAMILY" or r["patient_uhid"] != "UHID-100001"


# ---------------- admission: single admission, no date ----------------
def test_single_admission_without_date():
    from classifier.resolver import score as S
    row = idrow(uhid="UHID-700007", name="Anil Shetty", age_sex="40/M", sha="x")
    assert run([("a", "", row)])["a"]["admission_match_by"] == "only_admission_no_date"
    assert run([("a", "", row)], cfg=C.load())["a"]["admission_match_by"] == "none"


# ---------------- sheet / run-batch ----------------
def write_jsonl(p, rows):
    with open(p, "w") as f:
        for r in rows: f.write(json.dumps(r) + "\n")


def mk_batch(tmp):
    import csv
    with open(tmp / "reg.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(registry_rows()[0])); w.writeheader(); w.writerows(registry_rows())
    with open(tmp / "vis.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(visit_rows()[0])); w.writeheader(); w.writerows(visit_rows())
    write_jsonl(tmp / "files.jsonl", [{"file": "d/a.pdf", "sha256": "a", "batch": "d"}, {"file": "d/b.pdf", "sha256": "b", "batch": "d"}, {"file": "e/c.pdf", "sha256": "c", "batch": "e"}])
    write_jsonl(tmp / "id.jsonl", [idrow(sha="a", date="2026-07-12"), {"sha256": "b", "pages": [pg(1)]}, {"sha256": "c", "pages": [pg(1)]}])
    write_jsonl(tmp / "pages.jsonl", [{"sha256": s, "page": p, "form_code": "X", "form_name": "Form X"} for s in "abc" for p in (1, 2)])
    write_jsonl(tmp / "labels.jsonl", [{"file": "d/a.pdf", "label": "UHID-100001"}, {"file": "d/b.pdf", "label": "UHID-100001"}])


def test_run_batch_offline_resumable_sheet_and_calibration(tmp_path):
    from classifier.resolver.cli import main
    import openpyxl
    mk_batch(tmp_path)
    out = tmp_path / "out"
    args = ["run-batch", "--files", str(tmp_path / "files.jsonl"), "--identity", str(tmp_path / "id.jsonl"), "--registry", str(tmp_path / "reg.csv"),
            "--visits", str(tmp_path / "vis.csv"), "--out-dir", str(out), "--pages", str(tmp_path / "pages.jsonl"), "--labels", str(tmp_path / "labels.jsonl"), "--offline"]
    assert main(args) == 0
    res = {json.loads(l)["file"]: json.loads(l) for l in open(out / "results.jsonl")}
    assert res["d/a.pdf"]["rung"] == "R1" and res["d/b.pdf"]["rung"] == "FAMILY" and res["e/c.pdf"]["status"] == "unresolved"
    prog = json.load(open(out / "progress.json")); assert prog["complete"] and prog["linked"] == 2
    cal = json.load(open(out / "calibration.json")); assert cal["per_rung"]["FAMILY"]["precision"] == 1.0
    wb = openpyxl.load_workbook(out / "patients.xlsx", read_only=True)
    assert wb.sheetnames == ["Pages", "Patients", "Unlinked", "Method"]
    rows = list(wb["Pages"].iter_rows(values_only=True)); assert len(rows) == 7 and sum(1 for r in rows[1:] if r[2] == "linked") == 4
    assert len(list(wb["Unlinked"].iter_rows(values_only=True))) == 3
    # the standalone sheet command agrees
    assert main(["sheet", "--results", str(out / "results.jsonl"), "--files", str(tmp_path / "files.jsonl"), "--pages", str(tmp_path / "pages.jsonl"),
                 "--identity", str(tmp_path / "id.jsonl"), "--registry", str(tmp_path / "reg.csv"), "--visits", str(tmp_path / "vis.csv"), "--out", str(tmp_path / "s.xlsx")]) == 0


def test_prompts_match_the_11_dec_run():
    p = os.path.expanduser("~/rcr/adj/adj.py")
    if not os.path.exists(p): pytest.skip("legacy run not on this machine")
    import ast
    d = {n.targets[0].id: ast.literal_eval(n.value) for n in ast.parse(open(p).read()).body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in ("SYS_ISSUER", "SYS_ADJ")}
    assert d["SYS_ISSUER"] == I.SYS_ISSUER and d["SYS_ADJ"] == AB.SYS_ADJ


def test_family_skips_outside_documents_and_folders_with_another_registered_uhid():
    outside = idrow(uhid="", name="", hospital="City Diagnostics Lab", sha="b")
    r = fam(outside)["b"]
    assert r["rung"] != "FAMILY"
    # a third file prints another registered patient's UHID but fails its own page link (name does not agree): folder is not single-patient
    other = idrow(uhid="UHID-700007", name="Anil Shetty", age_sex="75/F", sha="c")           # name agrees with the registered person; age/sex do not
    recs = run([("a", "F1", idrow(sha="a")), ("c", "F1", other), ("b", "F1", {"sha256": "b", "pages": [pg(1)]})])
    assert recs["c"]["status"] == "unresolved" and recs["b"]["status"] == "unresolved"
    assert recs["b"]["rung_verdicts"]["FAMILY"]["reason"] == "folder_holds_other_uhid"


def test_bare_registered_uhid_misread_does_not_block_family():
    # a page UHID that lands on another registered patient but with no name on the page is a possible misread, not a second patient
    recs = run([("a", "F1", idrow(sha="a")), ("c", "F1", idrow(uhid="UHID-700007", name="", age_sex="", sha="c")), ("b", "F1", {"sha256": "b", "pages": [pg(1)]})])
    assert recs["b"]["rung_verdicts"]["FAMILY"].get("reason") != "folder_holds_other_uhid"


def test_family_date_check_uses_earlier_reads_too():
    row = idrow(uhid="", name="", sha="b")
    row["pages"][0]["document_date"] = ""
    row["reads"] = [{"uhid": "", "patient_name": "", "document_date": ""}, {"uhid": "", "patient_name": "", "document_date": "2021-01-02"}]
    assert fam(row)["b"]["rung_verdicts"]["FAMILY"]["reason"] == "date_outside_admissions"
