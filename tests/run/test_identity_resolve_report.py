import json, os, textwrap
import pytest
from classifier.run.config import Ctx, HOSPITALS, read_jsonl, write_jsonl_atomic
from classifier.run import identity_stage, resolve_stage, sheet_stage, report_stage, compare_v5

UID = HOSPITALS["EHRC"]["uid"]
A, B = "a" * 64, "b" * 64
STUB = textwrap.dedent('''
    import sys, json, os
    a = sys.argv[1:]
    def opt(k): return a[a.index(k) + 1] if k in a else None
    if a[0] == "run-batch":
        out = opt("--out-dir"); os.makedirs(out, exist_ok=True)
        fs = [json.loads(l) for l in open(opt("--files"))]
        with open(out + "/results.jsonl", "w") as f:
            for i, r in enumerate(fs):
                f.write(json.dumps({"file": r["file"], "status": "linked" if i == 0 else "unresolved", "patient_uhid": "U1", "rung": "R1", "flags": []}) + "\\n")
        json.dump({"complete": True}, open(out + "/progress.json", "w"))
        open(os.environ["STUB_LOG"], "a").write(" ".join(a) + "\\n")
    elif a[0] == "sheet":
        open(opt("--out"), "wb").write(b"x")
''')


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    rp = tmp_path / "rp"; (rp / "classifier" / "resolver").mkdir(parents=True)
    (rp / "classifier" / "__init__.py").write_text(""); (rp / "classifier" / "resolver" / "__init__.py").write_text("")
    (rp / "classifier" / "resolver" / "__main__.py").write_text(STUB)
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "stub.log"))
    reg = tmp_path / "reg.csv"
    reg.write_text(f"uhid,patient_name,gender,age,hospital_uid\nU1,X,M,3,{UID}\nU9,Y,F,4,other\n")
    vis = tmp_path / "vis.csv"
    vis.write_text(f"src,uhid,ip,adm,dis,hospital_uid\ns,U1,I1,d,d,{UID}\ns,U9,I2,d,d,other\n")
    c = Ctx(out=str(tmp_path / "out"), hospital="EHRC", registry=str(reg), visits=str(vis), resolver_path=str(rp), log=lambda *a: None)
    write_jsonl_atomic(c.files_jsonl, [{"file": "f1", "sha256": A, "rel": "d1/f1.pdf"}, {"file": "f2", "sha256": B, "rel": "d1/f2.pdf"}])
    write_jsonl_atomic(c.pages_jsonl, [{"id": A + "_0", "sha256": A, "page": 0, "form_code": "LAB", "decided_by": "t", "vendor": "v1"},
                                      {"id": B + "_0", "sha256": B, "page": 0, "form_code": "", "decided_by": "t", "vendor": "v1", "blank": True}])
    return c


def test_identity_sources(ctx, tmp_path):
    write_jsonl_atomic(ctx.read_out, [{"kind": "extract", "doc_id": "d", "page_ids": [A + "_0", A + "_1"],
                                       "identity": {"uhid": {"value": "U1"}, "patient_name": {"value": "N"}}}])
    write_jsonl_atomic(str(tmp_path / "cache.jsonl"), [{"sha256": B, "uhid": "U2", "pages": []}, {"sha256": "c" * 64, "error": "x"}])
    ctx.identity_cache = str(tmp_path / "cache.jsonl")
    info = identity_stage.run(ctx)
    rows = {r["sha256"]: r for r in read_jsonl(ctx.identity_jsonl)}
    assert rows[A]["uhid"] == "U1" and [p["page"] for p in rows[A]["pages"]] == [1, 2]
    assert rows[B]["uhid"] == "U2" and info["from_reads"] == 1 and info["from_cache"] == 1 and info["no_identity"] == []
    assert identity_stage.run(ctx)["from_reads"] == 0           # idempotent


def test_identity_no_budget_lists_missing(ctx):
    info = identity_stage.run(ctx)
    assert sorted(info["no_identity"]) == [A, B]


def test_resolve_sheet_report(ctx):
    write_jsonl_atomic(ctx.identity_jsonl, [{"sha256": A, "uhid": "U1", "pages": []}])
    info = resolve_stage.run(ctx)
    assert info["registry_rows"] == 1 and info["visits_rows"] == 1 and info["results"] == 2
    assert [r["page"] for r in read_jsonl(ctx.p("resolve", "pages.jsonl"))] == [1, 1]
    log = open(os.environ["STUB_LOG"]).read()
    assert "--offline" in log and "--cap-usd" not in log
    assert "skipped" in resolve_stage.run(ctx)
    assert len(open(os.environ["STUB_LOG"]).read().splitlines()) == 1
    assert sheet_stage.run(ctx)["rc"] == 0 and os.path.exists(ctx.sheet_xlsx)
    info = report_stage.run(ctx)
    rep = json.load(open(ctx.report_json))
    assert rep["counts"]["pages"] == 2 and rep["counts"]["blank"] == 1 and rep["link"]["status"] == {"linked": 1, "unresolved": 1}
    assert rep["vendors"]["v1"]["linked_pct"] == 50.0
    assert "U1" not in open(ctx.report_md).read()


def test_resolver_missing(ctx, monkeypatch):
    import importlib.util
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a, **k: None if name == "classifier.resolver" else real(name, *a, **k))      # the resolver now ships in this repo: simulate it not being importable
    ctx.resolver_path = None
    write_jsonl_atomic(ctx.identity_jsonl, [])
    with pytest.raises(RuntimeError, match="resolver"):
        resolve_stage.run(ctx)


def test_compare(ctx, tmp_path):
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Pages"
    ws.append(["File id", "Page", "Form code", "UHID", "Link status", "Why unlinked", "Decided by"])
    ws.append([A[:16], 1, "LAB", "U1", "linked", "", "t"])
    ws.append([B[:16], 1, "RX", "U5", "linked", "", "t"])
    ws.append(["z" * 16, 1, "RX", "", "unlinked", "no_id", "t"])
    x = str(tmp_path / "v5.xlsx"); wb.save(x)
    write_jsonl_atomic(ctx.p("resolve", "results.jsonl"), [{"file": "f1", "status": "linked", "patient_uhid": "U1"}, {"file": "f2", "status": "unresolved"}])
    out = compare_v5.compare_with_sheet(ctx, x)
    assert out["matched_pages"] == 2 and out["classification_agreement_pct"] == 50.0
    assert out["linking"]["uhid_equal"] == 1 and out["linking"]["linked_in_ref_only"] == 1
    assert os.path.exists(ctx.p("report", "compare_v5.md"))


def _decision(action="link", **kw):
    return {"decision_id": "d1", "ts": "2026-12-12T10:00:00.000000Z", "user": "dr@example.test", "hospital": "EHRC", "sha256": A, "action": action, "individual_id": "i1", **kw}


def test_resolve_stage_passes_review_decisions_and_reruns_when_they_change(ctx, tmp_path):
    log = lambda: open(tmp_path / "stub.log").read().splitlines()
    ctx.resolver_offline = True
    resolve_stage.run(ctx)
    assert "--decisions" not in log()[0]                                   # no decisions configured: command unchanged
    src = tmp_path / "decisions"; src.mkdir()
    (src / "a.jsonl").write_text(json.dumps(_decision()) + "\n")
    ctx.decisions = str(src)
    info = resolve_stage.run(ctx)
    snap = os.path.join(ctx.p("resolve", "decisions"), "snapshot.jsonl")
    assert info["decisions"] == {"source": str(src), "count": 1} and "skipped" not in info
    assert f"--decisions {os.path.dirname(snap)}" in log()[-1] and json.loads(open(snap).readline())["action"] == "link"   # the run reads the snapshot, not the live source
    n = len(log()); assert resolve_stage.run(ctx).get("skipped") and len(log()) == n                 # same decisions: skipped
    (src / "b.jsonl").write_text(json.dumps(_decision("not_patient", t="x", decision_id="d2")) + "\n")
    info = resolve_stage.run(ctx)
    assert "skipped" not in info and info["decisions"]["count"] == 2 and len(log()) == n + 1       # a new decision reruns the resolver


def test_resolve_stage_unreadable_decisions_stop_the_stage(ctx, monkeypatch, tmp_path):
    from classifier.review import store
    def boom(spec): raise OSError("no access to " + spec)
    monkeypatch.setattr(store, "load_decisions", boom)
    ctx.decisions = "gs://clinical-infra-mrd-drive-mirror/review/decisions/"; ctx.resolver_offline = True
    with pytest.raises(OSError):
        resolve_stage.run(ctx)
    assert not os.path.exists(tmp_path / "stub.log")                        # the resolver never ran without the decisions


def test_cli_default_decisions_source_is_the_mirror_bucket():
    from classifier.run import cli
    a = cli.build_parser().parse_args(["--source", "x", "--hospital", "EHRC", "--out", "o"])
    assert cli.build_ctx(a).decisions == "gs://clinical-infra-mrd-drive-mirror/review/decisions/"
    assert cli.build_ctx(cli.build_parser().parse_args(["--source", "x", "--hospital", "EHRC", "--out", "o", "--no-decisions"])).decisions is None
