"""Refuter tests for bioartefact-e2e-build (Opus refuter). strict xfail = a finding the builder must fix; remove the marker when fixed."""
import hashlib, json, os, re, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import catalogue_learn as CL, cli, novelty_report, read_stage, sources, resolve_stage, orchestrator
from classifier.run.config import Ctx, STAGES, read_jsonl, write_jsonl_atomic
from .test_catalogue_learn import mkctx, FakeOpus, new_reply, imgs, SHA
from .test_identity_resolve_report import ctx as resolver_ctx  # noqa: F401  (fixture with a stub resolver)

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _row(rel, sha): return {"rel": rel, "sha256": sha, "size": 1, "mtime": 1, "kind": "pdf", "object": "x", "status": "exists"}


# ---------------------------------------------------------------- BLOCKER: wrong-patient risk via resolver folder grouping
@pytest.mark.xfail(strict=True, reason="BLOCKER: files.jsonl batch = vendor, but the resolver treats batch as the case folder (siblings, FAMILY)")
def test_resolver_batch_is_the_case_folder_not_the_vendor(tmp_path):
    src = tmp_path / "s.jsonl"
    write_jsonl_atomic(str(src), [_row("RCR/vendX/caseP/f1.pdf", "a" * 64), _row("RCR/vendX/caseQ/f2.pdf", "b" * 64)])
    c = Ctx(out=str(tmp_path / "o"), hospital="EHRC", source=str(src), log=lambda *a: None)
    sources.run(c)
    f = {r["sha256"][0]: r for r in read_jsonl(c.files_jsonl)}
    # two different patients' case folders under one vendor must never be one resolver "folder"
    assert f["a"]["batch"] != f["b"]["batch"]


# ---------------------------------------------------------------- MAJOR: resolver run with the looser BATCH_PROFILE
@pytest.mark.xfail(strict=True, reason="MAJOR: run-batch is called without --reviewed-defaults, so resolver BATCH_PROFILE (looser) applies")
def test_resolver_called_with_reviewed_defaults(resolver_ctx, tmp_path):
    write_jsonl_atomic(resolver_ctx.identity_jsonl, [{"sha256": "a" * 64, "uhid": "U1", "pages": []}])
    resolve_stage.run(resolver_ctx)
    cmd = open(tmp_path / "stub.log").read()
    assert "--reviewed-defaults" in cmd


# ---------------------------------------------------------------- MAJOR: PHI in git (real identifiers in tests/docstrings)
def _h(s): return hashlib.sha256(s.encode()).hexdigest()[:16]


# sha256[:16] of two identifiers that also occur in local real patient data (a read UHID and a case-folder name); values not stored here.
REAL_ID_HASHES = {"28dfefb979ebe4be", "d0eaa1e9c8c1c939"}


@pytest.mark.xfail(strict=True, reason="MAJOR: tests/run/test_dupes_hints.py, test_learning.py and folders.py docstring carry identifiers found in real patient data")
def test_no_real_identifiers_in_branch_sources():
    tok = re.compile(r"[A-Z]{1,4}\d{2,4}[-/]\d{4,8}|\b\d{5,8}\b")
    hits = []
    for d in ("classifier/run", "tests/run", "docs"):
        for root, _, fs in os.walk(os.path.join(REPO, d)):
            for fn in fs:
                if not fn.endswith((".py", ".md")) or fn == os.path.basename(__file__): continue
                p = os.path.join(root, fn)
                for t in tok.findall(open(p, encoding="utf-8", errors="replace").read()):
                    if _h(t.replace("/", "-")) in REAL_ID_HASHES: hits.append(os.path.relpath(p, REPO))
    assert not hits, sorted(set(hits))


# ---------------------------------------------------------------- MAJOR: catalogue versions default into the repo working tree
@pytest.mark.xfail(strict=True, reason="MAJOR: default catalogue_dir is <repo>/taxonomy/versions; learned titles land in the git tree, not under --out")
def test_catalogue_versions_default_under_out(tmp_path):
    c = Ctx(out=str(tmp_path / "o"), hospital="EHRC")
    assert os.path.abspath(CL.catalogue_dir(c)).startswith(os.path.abspath(c.out))


# ---------------------------------------------------------------- MAJOR: spend cap is per stage, not per run
@pytest.mark.xfail(strict=True, reason="MAJOR: novelty Meter starts at the full --max-usd, ignoring spend already recorded by read/identity/resolve")
def test_novelty_respects_spend_already_made(tmp_path):
    c = mkctx(tmp_path, usd=1.0)
    os.makedirs(os.path.dirname(c.read_summary), exist_ok=True)
    json.dump({"cost_usd": 1.0}, open(c.read_summary, "w"))          # the whole cap is already spent by readers
    opus = FakeOpus(new_reply())
    novelty_report.run(c, client=opus, confirm=lambda *a: new_reply(), images=imgs)
    assert opus.calls == 0


# ---------------------------------------------------------------- MAJOR: novelty killed after the new version, before reclassify
@pytest.mark.xfail(strict=True, reason="MAJOR: a kill between write_version and reclassify leaves pages on the old labels for good")
def test_novelty_kill_mid_stage_then_rerun_reclassifies(tmp_path, monkeypatch):
    c = mkctx(tmp_path)
    write_jsonl_atomic(c.pages_jsonl, [{"id": SHA(i) + "_0000", "sha256": SHA(i), "page": 0, "decided_by": "pending_model", "form_code": None} for i in range(1, 5)])
    real = CL.reclassify
    def killed(*a, **k): raise KeyboardInterrupt("killed")
    monkeypatch.setattr(CL, "reclassify", killed)
    with pytest.raises(KeyboardInterrupt):
        novelty_report.run(c, client=FakeOpus(new_reply()), confirm=lambda *a: new_reply(), images=imgs)
    monkeypatch.setattr(CL, "reclassify", real)
    novelty_report.run(c, client=FakeOpus(new_reply()), confirm=lambda *a: new_reply(), images=imgs)
    rows = read_jsonl(c.pages_jsonl)
    assert {r["form_code"] for r in rows} == {"ZZ_NEW_FORM"} and {r["catalogue_version"] for r in rows} == {"v1.4"}


# ---------------------------------------------------------------- checks that hold (regression guards)
def test_student_off_and_bedrock_not_named_by_default(tmp_path):
    a = cli.build_parser().parse_args(["--source", "s", "--hospital", "EHBR", "--out", str(tmp_path)])
    c = cli.build_ctx(a)
    assert c.student is False and c.readers == [] and c.max_usd == 0.0 and c.resolver_offline is True and c.uid == "F8jrPHlVTWsvNtB1Iz0k"
    assert cli.parse_readers("bedrock,max-lanes") == ["max-lanes", "bedrock"]


def test_bedrock_runner_never_built_unless_named(tmp_path):
    c = Ctx(out=str(tmp_path / "o"), hospital="EHRC", max_usd=10.0, readers=["max-lanes"], log=lambda *a: None)
    write_jsonl_atomic(c.pages_jsonl, [{"id": "a" * 64 + "_0000", "sha256": "a" * 64, "page": 0, "form_code": "DISCHARGE_SUMMARY"}])
    def boom(*a, **k): raise AssertionError("bedrock runner built")
    s = read_stage.run(c, runner_factory=boom)
    assert "bedrock" not in s["readers"]
    c.readers = ["bedrock"]; c.max_usd = 0.0
    assert read_stage.run(c, runner_factory=boom)["readers"]["bedrock"]["status"].startswith("disabled")


def test_hospital_code_drives_registry_filter(tmp_path):
    from classifier.run.config import HOSPITALS
    reg = tmp_path / "r.csv"
    reg.write_text("uhid,patient_name,gender,age,hospital_uid\n" + "".join(f"U{c},N,M,1,{h['uid']}\n" for c, h in HOSPITALS.items()))
    for code in HOSPITALS:
        out = tmp_path / code / "reg.csv"
        assert resolve_stage.filter_csv(str(reg), str(out), HOSPITALS[code]["uid"], convert=resolve_stage._registry_row) == 1
        assert f"U{code}" in out.read_text() and all(f"U{o}" not in out.read_text() for o in HOSPITALS if o != code)


def test_orchestrator_kill_mid_stage_resumes(tmp_path):
    calls = []
    def ok(name): return lambda c: calls.append(name) or {"n": 1}
    def killed(c): raise KeyboardInterrupt
    c = Ctx(out=str(tmp_path / "o"), hospital="EHRC", stages=["ingest", "route"], log=lambda *a: None)
    with pytest.raises(KeyboardInterrupt):                      # a real kill is not an Exception: state must stay resumable
        orchestrator.run(c, hooks={"stage_fns": {"ingest": ok("ingest"), "route": killed}})
    ok_, st = orchestrator.run(c, hooks={"stage_fns": {"ingest": ok("ingest"), "route": ok("route")}})
    assert ok_ and calls == ["ingest", "route"] and st["route"]["done"]
