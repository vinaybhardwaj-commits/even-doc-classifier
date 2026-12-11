import json, os
from classifier.run.config import Ctx, read_jsonl, write_jsonl_atomic
from classifier.run import sources, folders, resolve_stage, report_stage

A, B, C = "a" * 64, "b" * 64, "c" * 64


def test_parse_hint():
    P = folders.parse_folder_hint
    assert P("AH0000-000001") == "AH0000-000001" and P("AH0000/000001") == "AH0000-000001"
    assert P("UHID 100001") == "100001" and P("100001") == "100001"
    assert P("Dr Smith 100001") is None and P("12") is None and P("Ward A") is None


def _ctx(tmp_path, rows):
    src = tmp_path / "src.jsonl"
    write_jsonl_atomic(str(src), rows)
    return Ctx(out=str(tmp_path / "o"), hospital="EHRC", source=str(src), log=lambda *a: None)


def _row(rel, sha): return {"rel": rel, "sha256": sha, "size": 1, "mtime": 1, "kind": "pdf", "object": "x", "status": "exists"}


def _rows():
    return [_row("RCR/vendX/AH0000-000001/f1.pdf", A), _row("RCR/vendY/100001/f1copy.pdf", A),
            _row("RCR/vendX/AH0000-000001/f2.pdf", B), _row("RCR/vendY/100001/f3.pdf", C)]


def test_ingest_dupes_idempotent(tmp_path):
    ctx = _ctx(tmp_path, _rows())
    info = sources.run(ctx)
    f1 = read_jsonl(ctx.files_jsonl)
    assert info["rows"] == 3 and info["duplicate_across_folders"] == 1
    a = next(f for f in f1 if f["sha256"] == A)
    assert len(a["paths"]) == 2 and a["rel"] == a["paths"][0] and a["duplicate_across_folders"]
    assert a["folders"] == ["RCR/vendX/AH0000-000001", "RCR/vendY/100001"] and a["batches"] == ["vendX", "vendY"]
    assert a["folder_hints"] == ["AH0000-000001", "100001"] and a["folder_hint"] == "AH0000-000001"
    assert not next(f for f in f1 if f["sha256"] == B)["duplicate_across_folders"]
    sources.run(ctx)
    assert read_jsonl(ctx.files_jsonl) == f1                              # idempotent
    m = read_jsonl(ctx.ingest_manifest); ctx.source = ctx.ingest_manifest  # re-ingesting own manifest keeps paths
    sources.run(ctx)
    strip = lambda rs: [{k: v for k, v in r.items() if k != 'source'} for r in rs]
    assert strip(read_jsonl(ctx.files_jsonl)) == strip(f1)


def _resolved(tmp_path):
    ctx = _ctx(tmp_path, _rows()); sources.run(ctx)
    files = read_jsonl(ctx.files_jsonl)
    # A linked to P1 (folder x holds B->P1, folder y holds C->P2): the copy in folder y is misfiled
    res = [{"file": f["file"], "sha256": f["sha256"], "status": "linked", "patient_uhid": {A: "AH0000-000001", B: "AH0000-000001", C: "P2"}[f["sha256"]]} for f in files]
    write_jsonl_atomic(ctx.p("resolve", "results.jsonl"), res)
    return ctx


def test_flags(tmp_path):
    ctx = _resolved(tmp_path)
    fl = resolve_stage.write_flags(ctx)
    assert len(fl["folder_pairs"]) == 1
    assert [m["folder"] for m in fl["misfiled_copies"]] == ["RCR/vendY/100001"]
    assert fl["hint"] == {"agree": 2, "disagree": 1, "unlinked_with_hint": 0, "disagree_rate": 0.3333}
    # A: hints [AH.., 100001] vs AH0000-000001 -> agree; B agree; C: 100001 vs P2 -> disagree
    assert os.path.exists(ctx.p("resolve", "folder_flags.json"))
    path, n = resolve_stage.hints_file(ctx); assert n == 3


def test_report(tmp_path):
    ctx = _resolved(tmp_path); resolve_stage.write_flags(ctx)
    write_jsonl_atomic(ctx.pages_jsonl, [{"id": "p1", "sha256": A, "page": 0, "vendor": "vendX", "form_code": "F"}])
    rep = report_stage.build(ctx)
    d = rep["duplicates"]
    assert d["duplicate_files"] == 1 and len(d["same_file_under_two_case_folders"]) == 1 and len(d["misfiled_copies"]) == 1
    assert rep["vendors"]["vendX"]["same_file_under_two_case_folders"] == 1
    md = report_stage.render_md(rep)
    assert "Duplicate copies" in md and "AH2122" not in md and "100001" not in md and "Misfiled copies: 1" in md
    assert "catalogue" not in rep or isinstance(rep["catalogue"], dict)
