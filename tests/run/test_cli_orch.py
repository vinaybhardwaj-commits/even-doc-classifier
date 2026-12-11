"""CLI, orchestrator (resume/force/failure) and ingest (hospital filter, dedupe, vendor). No network."""
import json, os, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import cli, orchestrator, sources
from classifier.run.config import Ctx, STAGES, DEFAULT_STAGES, read_jsonl

SHA = lambda n: f"{n:064x}"
RCR, BR, IN = "EVEN RACE COURSE ROAD", "EVEN BANNERGHATTA ROAD", "EVEN INDIRANAGAR"


def manifest(tmp, rows):
    p = str(tmp / "m.jsonl"); open(p, "w").write("".join(json.dumps(r) + "\n" for r in rows)); return p


def row(n, rel, status="exists"): return {"rel": rel, "size": 1, "mtime": 1, "kind": "pdf", "sha256": SHA(n), "object": f"objects/{SHA(n)}.pdf", "status": status}


def ctx_for(tmp, src, hospital="EHRC", **kw): return Ctx(out=str(tmp / "out"), hospital=hospital, source=src, log=lambda *a: None, **kw)


def test_hospital_filter_dedupe_vendor(tmp_path):
    m = manifest(tmp_path, [row(1, f"{RCR}/ITECH NEXUS/ER/a.pdf"), row(1, f"{RCR}/OTHER/dup.pdf"), row(2, f"{BR}/V/x.pdf"), row(3, f"{IN}/V/y.pdf"),
                            row(4, "MISC/loose/z.pdf"), row(5, f"{RCR}/only.pdf"), {"rel": "bad", "sha256": "zz"}])
    c = ctx_for(tmp_path, m); info = sources.run(c)
    assert info["rows"] == 3 and info["duplicates"] == 1 and info["dropped_other_hospital"] == 2 and info["hospital_unknown"] == 1 and info["bad_sha"] == 1
    by = {r["sha256"]: r for r in read_jsonl(c.ingest_manifest)}
    assert by[SHA(1)]["vendor"] == "ITECH NEXUS" and by[SHA(1)]["hospital"] == "EHRC"
    assert by[SHA(5)]["vendor"] is None and by[SHA(4)]["hospital"] is None      # file directly under root: no vendor; unknown hospital kept
    assert {r["sha256"] for r in read_jsonl(c.files_jsonl)} == {SHA(1), SHA(4), SHA(5)}
    before = open(c.ingest_manifest).read(); sources.run(c); assert open(c.ingest_manifest).read() == before      # idempotent


def test_other_hospital_ehbr_keeps_own(tmp_path):
    m = manifest(tmp_path, [row(1, f"{RCR}/V/a.pdf"), row(2, f"{BR}/V2/b.pdf")])
    c = ctx_for(tmp_path, m, "EHBR"); sources.run(c)
    assert [r["sha256"] for r in read_jsonl(c.ingest_manifest)] == [SHA(2)]


def test_directory_source_hashes_files(tmp_path):
    d = tmp_path / "EVEN RACE COURSE ROAD" / "VEND"; d.mkdir(parents=True)
    (d / "a.pdf").write_bytes(b"one"); (d / "b.pdf").write_bytes(b"one"); (d / "c.txt").write_bytes(b"skip")
    c = ctx_for(tmp_path, str(tmp_path / "EVEN RACE COURSE ROAD")); info = sources.run(c)
    rows = read_jsonl(c.ingest_manifest)
    assert info["rows"] == 1 and info["duplicates"] == 1 and rows[0]["kind"] == "pdf" and os.path.isabs(rows[0]["object"])


def test_readers_order_and_validation():
    assert cli.parse_readers("bedrock,max-lanes,modal-ft") == ["max-lanes", "modal-ft", "bedrock"]
    assert cli.parse_readers("") == []
    with pytest.raises(SystemExit): cli.parse_readers("nope")
    with pytest.raises(SystemExit): cli.parse_stages("ingest,bogus")


def fake_stages(calls, fail=None):
    def mk(n):
        def f(c):
            calls.append(n)
            if n == fail: raise RuntimeError("boom")
            return {"n": n}
        return f
    return {s: mk(s) for s in STAGES}


def test_resume_force_and_failure(tmp_path):
    calls = []; c = ctx_for(tmp_path, "x")
    ok, st = orchestrator.run(c, hooks={"stage_fns": fake_stages(calls)})
    assert ok and calls == DEFAULT_STAGES and "file" not in calls and all(st[s]["done"] and "at" in st[s] and st[s]["info"] == {"n": s} for s in DEFAULT_STAGES)      # `file` (GCS staging) runs only when named
    calls.clear(); ok, _ = orchestrator.run(c, hooks={"stage_fns": fake_stages(calls)}); assert ok and calls == []      # second run: no work
    ok, _ = orchestrator.run(c, force=["novelty", "route"], hooks={"stage_fns": fake_stages(calls)}); assert calls == ["route", "novelty"]
    # failure: recorded, stops, later stages not run, retried on the next run
    c2 = Ctx(out=str(tmp_path / "o2"), hospital="EHRC", source="x", log=lambda *a: None); calls.clear()
    ok, st = orchestrator.run(c2, hooks={"stage_fns": fake_stages(calls, fail="classify")})
    assert not ok and calls == ["ingest", "route", "classify"] and not st["classify"]["done"] and "boom" in st["classify"]["error"] and "read" not in st
    calls.clear(); ok, _ = orchestrator.run(c2, hooks={"stage_fns": fake_stages(calls)}); assert ok and calls[0] == "classify"


def test_cli_exit_codes_and_subset(tmp_path):
    calls = []
    args = ["--source", "x", "--hospital", "EHRC", "--out", str(tmp_path / "o"), "--stages", "route,ingest"]
    assert cli.main(args, hooks={"stage_fns": fake_stages(calls)}) == 0 and calls == ["ingest", "route"]
    assert cli.main(args + ["--force", "ingest"], hooks={"stage_fns": fake_stages(calls := [], fail="ingest")}) == 1


def test_missing_external_stage_is_clear(tmp_path):
    c = ctx_for(tmp_path, "x", stages=["read"])
    ok, st = orchestrator.run(c, hooks={"stage_fns": {}})
    # either the module exists (other agent merged) or the error names it
    assert ok or "classifier.run.read_stage" in st["read"]["error"]


def test_cli_sets_confirmer_only_with_novelty_proposals_and_promote_flag(tmp_path):
    base = ["--source", "x", "--hospital", "EHRC", "--out", str(tmp_path / "o")]
    assert cli.build_ctx(cli.build_parser().parse_args(base)).novelty_confirm is None
    fn = lambda *a: None
    c = cli.build_ctx(cli.build_parser().parse_args(base + ["--novelty-proposals"]), confirmer_factory=lambda ctx: fn); assert c.novelty_confirm is fn
    def boom(ctx): raise RuntimeError("no genai")
    assert cli.build_ctx(cli.build_parser().parse_args(base + ["--novelty-proposals"]), confirmer_factory=boom).novelty_confirm is None
    from classifier.run import catalogue_learn as CL
    out = tmp_path / "o2"; os.makedirs(out / "catalogue"); (out / "catalogue" / "form_catalogue_v1.4.csv").write_text("form_code\n")
    dest = tmp_path / "dest"
    assert cli.main(["--source", "x", "--hospital", "EHRC", "--out", str(out), "--stages", "ingest", "--promote-catalogue", str(dest)], hooks={"stage_fns": fake_stages([])}) == 0
    assert (dest / "form_catalogue_v1.4.csv").exists()
    assert cli.main(["--source", "x", "--hospital", "EHRC", "--out", str(tmp_path / "o3"), "--stages", "ingest"], hooks={"stage_fns": fake_stages([])}) == 0
    assert not os.path.exists(tmp_path / "o3" / "catalogue")                       # promotion never automatic


def test_orchestrator_reports_ledger_by_stage(tmp_path):
    from classifier.run import ledger as LG
    c = ctx_for(tmp_path, "x", stages=["ingest", "route"]); c.max_usd = 1.0
    fns = {"ingest": lambda cc: LG.for_ctx(cc).charge("classify.titles", 0.25) or {}, "route": lambda cc: {}}
    ok, st = orchestrator.run(c, hooks={"stage_fns": fns})
    assert ok and st["ledger"] == {"cap_usd": 1.0, "spent_usd": 0.25, "remaining_usd": 0.75, "by_stage": {"classify.titles": 0.25}}
    assert json.load(open(c.state))["ledger"]["by_stage"] == {"classify.titles": 0.25}
