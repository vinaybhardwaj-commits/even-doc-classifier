"""The pipeline's resolve stage and `resolver run-batch` (default profile) must give identical results; profile name + hash are logged. Synthetic data only."""
import csv, json, os
from classifier.resolver import cli as RCLI, config as C
from classifier.run import resolve_stage, ledger as LG, report_stage
from classifier.run.config import Ctx, read_jsonl, write_jsonl_atomic
from tests.resolver.helpers import registry_rows, visit_rows, idrow, RC

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _sha(i): return f"{i:02x}" * 32


def _fixture(tmp_path):
    """30 files: exact UHID, name only, name + date, wrong UHID, two files sharing a folder (family), empty reads."""
    files, ids = [], []
    people = [("UHID-100001", "Ramesh Kumar", "45/M", "2026-07-11", "IP-1234"), ("UHID-200002", "Lakshmi Devi", "60/F", "2026-08-02", ""),
              ("UHID-300003", "Priya Rao", "28/F", "2026-09-02", ""), ("UHID-700007", "Anil Shetty", "40/M", "", "")]
    for i in range(30):
        u, n, a, d, ip = people[(i // 3) % 4]                                                # one patient per case folder (3 files each)
        kind = i % 3
        if kind == 0: r = idrow(u, n, a, date=d, ip=ip)                                   # all fields: anchors the folder
        elif kind == 1: r = idrow("", n, a)                                               # name only (family / R4 candidates)
        else: r = idrow("", n, a, date=d)                                                 # name + date, no uhid
        if i == 13: r = idrow("UHID-999999", n, a, date=d)                                # unknown uhid
        if i == 20: r = {"pages": []}                                                     # unreadable
        r["sha256"] = _sha(i); r["pages"] = r.get("pages") or []
        files.append({"file": f"f{i}.pdf", "sha256": _sha(i), "batch": f"case{i // 3}", "rel": f"case{i // 3}/f{i}.pdf"})
        ids.append(r)
    reg = tmp_path / "kx_reg.csv"
    with open(reg, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(registry_rows()[0])); w.writeheader(); w.writerows(registry_rows())
    vis = tmp_path / "kx_vis.csv"
    with open(vis, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(visit_rows()[0])); w.writeheader(); w.writerows(visit_rows())
    return files, ids, str(reg), str(vis)


def _ctx(tmp_path, **kw):
    files, ids, reg, vis = _fixture(tmp_path)
    c = Ctx(out=str(tmp_path / "out"), hospital="EHRC", registry=reg, visits=vis, resolver_path=REPO, log=lambda *a: None, **kw)
    write_jsonl_atomic(c.files_jsonl, files)
    write_jsonl_atomic(c.identity_jsonl, ids)
    write_jsonl_atomic(c.pages_jsonl, [{"id": f["sha256"] + "_0", "sha256": f["sha256"], "page": 0, "form_code": "LAB", "decided_by": "t", "vendor": "v1"} for f in files])
    return c


def _direct(c, out, *extra):
    rc = RCLI.main(["run-batch", "--files", c.files_jsonl, "--identity", c.identity_jsonl, "--registry", c.p("resolve", "registry.csv"),
                    "--visits", c.p("resolve", "visits.csv"), "--pages", c.p("resolve", "pages.jsonl"), "--out-dir", str(out), "--offline", *extra])
    assert rc == 0
    return {r["file"]: r for r in read_jsonl(os.path.join(out, "results.jsonl"))}


def test_pipeline_resolve_equals_run_batch(tmp_path):
    c = _ctx(tmp_path)
    resolve_stage.run(c)
    pipe = {r["file"]: r for r in read_jsonl(c.p("resolve", "results.jsonl"))}
    direct = _direct(c, tmp_path / "direct")
    assert len(pipe) == len(direct) == 30
    assert pipe == direct                                            # byte-for-byte the same records, same rungs, same patients
    assert any(r["status"] == "linked" for r in pipe.values())


def test_fixture_is_sensitive_to_profile(tmp_path):
    """guards the test above: the reviewed profile must give a different answer on this fixture, else equality proves nothing"""
    c = _ctx(tmp_path); resolve_stage.run(c)
    batch = {r["file"]: r["status"] for r in read_jsonl(c.p("resolve", "results.jsonl"))}
    rev = {f: r["status"] for f, r in _direct(c, tmp_path / "rev", "--resolver-profile", "reviewed").items()}
    assert batch != rev and sum(s == "linked" for s in batch.values()) > sum(s == "linked" for s in rev.values())


def test_profile_logged_and_flag_wired(tmp_path):
    c = _ctx(tmp_path)
    info = resolve_stage.run(c)
    cfg = C.load_profile("batch")
    assert info["profile"] == C.profile_info("batch", cfg) and len(info["profile"]["hash"]) == 16
    assert json.load(open(c.p("resolve", "progress.json")))["profile"] == info["profile"]
    assert [r for r in LG.for_ctx(c).rows() if r.get("profile")][-1]["profile"] == info["profile"]
    assert LG.for_ctx(c).spent() == 0
    rep = report_stage.build(c)
    assert rep["link"]["profile"] == info["profile"] and "Resolver profile" in report_stage.render_md({**rep, "unknown_titles": [], "mixed_folders": []})
    c2 = _ctx(tmp_path / "x", resolver_profile="reviewed") if (tmp_path / "x").mkdir() is None else None
    assert resolve_stage.run(c2)["profile"]["name"] == "reviewed" != info["profile"]["name"]
    assert C.profile_info("batch", C.load_profile("batch"))["hash"] != C.profile_info("reviewed", C.load_profile("reviewed"))["hash"]


def test_profile_is_single_source():
    assert C.PROFILES["batch"] is C.BATCH_PROFILE and C.load_profile("batch") == C.load_batch()
    assert C.DEFAULT_PROFILE == "batch"
