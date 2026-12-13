"""classifier.run.batch: stage markers, lock, fetch, resume / retry / force, pipeline_error records, summary. Stages are stubbed (no models, no GCS): LocalStore stands in for both buckets."""
import json, os, stat, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import batch as B
from classifier.run.batch_store import LocalStore, StageMarkers, sync_up, sync_down
from classifier.run.config import Ctx, write_jsonl_atomic

BID = "B20261213-ABCDEF"; SHA1, SHA2, SHA3 = "a" * 64, "b" * 64, "c" * 64
PREFIX = f"filing-staging/ehrc/batch-{BID}"


def world(tmp_path, files=None, ref=True):
    inbox, mirror = LocalStore(str(tmp_path / "inbox")), LocalStore(str(tmp_path / "mirror"))
    files = files if files is not None else [{"sha256": SHA1, "original_name": "x.pdf", "ext": "pdf", "status": "received"}, {"sha256": SHA2, "original_name": "dir/y.jpg", "ext": "jpg", "status": "processed"},
                                             {"sha256": SHA3, "original_name": "dup.pdf", "ext": "pdf", "status": "duplicate"}]
    inbox.put(f"inbox/batches/{BID}/manifest.json", json.dumps({"batch_id": BID, "site": "EHRC", "operator": "o@x", "files": files}))
    for f in files:
        if f["status"] != "duplicate": inbox.put(f"inbox/objects/{f['sha256']}.{f['ext']}", b"%PDF-1.4 " + f["sha256"][:4].encode())
    if ref:
        for n in ("registry.csv", "visits.csv", "uid_map.csv"): mirror.put(f"ref/2026-12-13/{n}", "a,b\n1,2\n")
        mirror.put("ref/LATEST", "ref/2026-12-13/\n")
    return inbox, mirror


class Calls(dict):
    def fn(self, name, boom=None, info=None):
        def f(ctx):
            self[name] = self.get(name, 0) + 1
            if boom and boom(self[name]): raise RuntimeError(f"{name} exploded")
            if name == "file":      # a minimal filing package under the local filing dir, like file_stage's LocalSink
                base = os.path.join(ctx.filing_dir, *ctx.filing_prefix.split("/")); os.makedirs(base, exist_ok=True)
                open(os.path.join(base, "manifest.jsonl"), "w").write('{"doc_id": "d1", "status": "filed"}\n')
                open(os.path.join(base, "summary.json"), "w").write(json.dumps({"documents": 1, "files": 2, "pages": 3, "linked": 1, "linked_pct": 100.0, "by_status": {"filed": 1}}))
                open(os.path.join(base, "blank_form.jsonl"), "w").write("")
            os.makedirs(ctx.out, exist_ok=True); open(os.path.join(ctx.out, f"{name}.touch"), "w").write("1")
            return info or {"stage": name}
        return f


def hooks_for(calls, **boom):
    sf = {n: calls.fn(n, boom.get(n)) for n in ("ingest", "route", "classify", "read", "identity", "resolve", "report", "file")}
    return {"stage_fns": sf, "custom": {"doclevel": calls.fn("doclevel", boom.get("doclevel")), "review": calls.fn("review", boom.get("review"))}}


def args(tmp_path, extra=()):
    a = B.parser().parse_args(["--batch", BID, "--work-dir", str(tmp_path / "work"), "--local-root", str(tmp_path), "--attempts", "3", "--backoff", "20", "--decisions", "none", *extra])
    a.hospitals, a.force = ["EHRC"], [x for x in a.force.split(",") if x]; a.decisions = None; a.review_sink = str(tmp_path / "mirror"); return a


def go(tmp_path, calls, inbox, mirror, extra=(), sleeps=None, **boom):
    return B.run_batch(args(tmp_path, extra), inbox, mirror, hooks=hooks_for(calls, **boom), sleep=(sleeps.append if sleeps is not None else (lambda s: None)), log=lambda s: None)


# ---------------------------------------------------------------- markers, lock, sync
def test_markers_set_get_clear_from(tmp_path):
    m = StageMarkers(LocalStore(str(tmp_path)), "pipeline/markers/X"); order = ["a", "b", "c"]
    assert m.get("a") is None
    for s in order: m.set(s, {"n": 1})
    assert m.get("b")["info"] == {"n": 1}
    m.clear_from("b", order)
    assert m.get("a") and m.get("b") is None and m.get("c") is None


def test_lock_busy_same_holder_expiry_release(tmp_path):
    s = LocalStore(str(tmp_path)); t = [1000.0]
    assert B.acquire_lock(s, BID, "h1", now=lambda: t[0])
    assert not B.acquire_lock(s, BID, "h2", now=lambda: t[0] + 10)               # busy
    assert B.acquire_lock(s, BID, "h1", now=lambda: t[0] + 10)                   # same Cloud Run execution (task retry)
    assert B.acquire_lock(s, BID, "h2", now=lambda: t[0] + 10 + B.LOCK_TTL_S + 5)     # dead holder (the lock was refreshed at t+10)
    B.release_lock(s, BID, "h1"); assert s.exists(f"pipeline/locks/{BID}.json")  # not the holder: kept
    B.release_lock(s, BID, "h2"); assert not s.exists(f"pipeline/locks/{BID}.json")


def test_sync_up_down_roundtrip_and_prune(tmp_path):
    d = tmp_path / "d"; (d / "s").mkdir(parents=True); (d / "s" / "f.txt").write_text("1"); (d / "g.txt").write_text("2")
    st = LocalStore(str(tmp_path / "st")); st.put("p/old.txt", b"x")
    assert sync_up(st, str(d), "p/", delete_stale=True) == 2 and not st.exists("p/old.txt")
    out = tmp_path / "o"; assert sync_down(st, "p/", str(out)) == 2 and (out / "s" / "f.txt").read_text() == "1"


# ---------------------------------------------------------------- fetch
def test_fetch_objects_filters_status_dups_kinds_and_falls_back_to_mirror(tmp_path):
    files = [{"sha256": SHA1, "original_name": "a/b/x.pdf", "ext": "pdf", "status": "received"}, {"sha256": SHA1, "original_name": "x2.pdf", "ext": "pdf", "status": "received"},
             {"sha256": SHA2, "original_name": "y.pdf", "ext": "pdf", "status": "needs_attention"}, {"sha256": SHA3, "original_name": "d.pdf", "ext": "pdf", "status": "duplicate"},
             {"sha256": "d" * 64, "original_name": "z.docx", "ext": "docx", "status": "received"}, {"sha256": "e" * 64, "original_name": "gone.pdf", "ext": "pdf", "status": "received"}]
    inbox, mirror = world(tmp_path, files=[f for f in files if f["sha256"] in (SHA1, SHA2, SHA3)])
    inbox.delete(f"inbox/objects/{SHA2}.pdf"); mirror.put(f"objects/{SHA2}.pdf", b"%PDF mirror")
    m = {"batch_id": BID, "_hospital": "EHRC", "files": files}
    rows, problems = B.fetch_objects(inbox, mirror, m, str(tmp_path / "objs"))
    assert sorted(r["sha256"] for r in rows) == [SHA1, SHA2]
    assert rows[0]["rel"].endswith(f"/{BID}/{SHA1[:12]}_x.pdf") and os.path.isfile(rows[0]["object"])
    assert {(p["sha256"][0], p["error"]) for p in problems} == {("d", "unsupported_kind"), ("e", "object_missing")}
    assert open(os.path.join(str(tmp_path / "objs"), f"{SHA2}.pdf"), "rb").read() == b"%PDF mirror"


def test_fetch_reference_latest_and_missing(tmp_path):
    _, mirror = world(tmp_path)
    assert B.fetch_reference(mirror, None, str(tmp_path / "ref"), lambda s: None) == "ref/2026-12-13/"
    mirror.delete("ref/2026-12-13/uid_map.csv")
    with pytest.raises(B.BatchError, match="uid_map.csv"): B.fetch_reference(mirror, "ref/2026-12-13/", str(tmp_path / "ref2"), lambda s: None)
    with pytest.raises(B.BatchError, match="LATEST"): B.fetch_reference(LocalStore(str(tmp_path / "empty")), None, str(tmp_path / "ref3"), lambda s: None)


# ---------------------------------------------------------------- the runner
def test_full_run_writes_package_markers_summary_and_is_idempotent(tmp_path):
    inbox, mirror = world(tmp_path); calls = Calls()
    rc, s = go(tmp_path, calls, inbox, mirror)
    assert rc == 0 and s["status"] == "ok" and set(calls) == set(B.PIPELINE_STAGES) and all(v == 1 for v in calls.values())
    assert s["files"]["to_process"] == 2                                          # the duplicate is not processed
    assert all(StageMarkers(mirror, f"pipeline/markers/{BID}").get(x) for x in B.PIPELINE_STAGES)
    assert mirror.exists(f"{PREFIX}/manifest.jsonl") and mirror.exists(f"{PREFIX}/summary.json")
    summ = json.loads(mirror.get(f"{PREFIX}/run_summary.json"))
    assert summ["status"] == "ok" and summ["reference_data"] == "ref/2026-12-13/" and summ["counts"]["filing"]["documents"] == 1 and "cost" in summ and set(summ["stages"]) == set(B.PIPELINE_STAGES)
    assert not mirror.exists(f"pipeline/locks/{BID}.json")
    rc2, s2 = go(tmp_path, calls, inbox, mirror)                                  # same batch again: every stage skipped by its marker
    assert rc2 == 0 and all(v == 1 for v in calls.values()) and all(v.get("skipped") == "marker" for v in s2["stages"].values())


def test_resume_in_a_fresh_container_runs_only_the_failed_stage(tmp_path):
    inbox, mirror = world(tmp_path); calls = Calls()
    rc, s = go(tmp_path, calls, inbox, mirror, extra=["--attempts", "1"], file=lambda n: True)
    assert rc == 1 and s["status"] == "failed" and calls["file"] == 1 and not StageMarkers(mirror, f"pipeline/markers/{BID}").get("file")
    assert not mirror.exists(f"pipeline/locks/{BID}.json") and mirror.exists(f"{PREFIX}/run_summary.json")      # failure is reported and the lock released
    import shutil; shutil.rmtree(tmp_path / "work")                                # new container: empty disk
    rc, s = go(tmp_path, calls, inbox, mirror)
    assert rc == 0 and calls["file"] == 2 and calls["classify"] == 1 and calls["resolve"] == 1 and calls["doclevel"] == 1      # earlier stages were NOT run again
    assert os.path.isfile(tmp_path / "work" / BID / "out" / "classify.touch")     # their outputs came back from the stage sync


def test_model_stage_is_retried_with_backoff_then_gives_up(tmp_path):
    inbox, mirror = world(tmp_path); calls = Calls(); sl = []
    rc, s = go(tmp_path, calls, inbox, mirror, sleeps=sl, classify=lambda n: n < 3)       # fails twice, third attempt works
    assert rc == 0 and calls["classify"] == 3 and sl == [20, 60] and len(s["errors"]) == 2
    calls2 = Calls(); sl2 = []; inbox, mirror = world(tmp_path / "w2")
    rc, s = go(tmp_path / "w2", calls2, inbox, mirror, sleeps=sl2, read=lambda n: True)
    assert rc == 1 and calls2["read"] == 3 and sl2 == [20, 60] and "resolve" not in calls2


def test_non_model_stage_is_not_retried(tmp_path):
    inbox, mirror = world(tmp_path); calls = Calls()
    rc, _ = go(tmp_path, calls, inbox, mirror, report=lambda n: True)
    assert rc == 1 and calls["report"] == 1


def test_force_clears_that_marker_and_every_later_one(tmp_path):
    inbox, mirror = world(tmp_path); calls = Calls(); go(tmp_path, calls, inbox, mirror)
    rc, _ = go(tmp_path, calls, inbox, mirror, extra=["--force", "identity"])
    assert rc == 0 and calls["ingest"] == calls["read"] == 1 and all(calls[x] == 2 for x in ("identity", "resolve", "doclevel", "report", "file", "review"))


def test_busy_batch_is_left_alone(tmp_path):
    inbox, mirror = world(tmp_path); calls = Calls()
    assert B.acquire_lock(mirror, BID, "someone-else")
    rc, s = go(tmp_path, calls, inbox, mirror)
    assert rc == 0 and s["status"] == "busy" and not calls and mirror.exists(f"pipeline/locks/{BID}.json")


def test_unknown_or_disabled_site_fails_before_any_stage(tmp_path):
    inbox, mirror = world(tmp_path); calls = Calls(); m = json.loads(inbox.get(f"inbox/batches/{BID}/manifest.json")); m["site"] = "EHBR"
    inbox.put(f"inbox/batches/{BID}/manifest.json", json.dumps(m))
    rc, s = go(tmp_path, calls, inbox, mirror)
    assert rc == 1 and not calls and "not enabled" in s["errors"][-1]["error"]


def test_empty_batch_skips_stages_and_still_summarises(tmp_path):
    inbox, mirror = world(tmp_path, files=[{"sha256": SHA1, "original_name": "x.pdf", "ext": "pdf", "status": "duplicate"}]); calls = Calls()
    rc, s = go(tmp_path, calls, inbox, mirror)
    assert rc == 0 and s["files"]["to_process"] == 0 and list(calls) == ["ingest"]


def test_bad_batch_id_is_refused():
    with pytest.raises(SystemExit): B.main(["--batch", "../../x", "--local-root", "/nonexistent"])


# ---------------------------------------------------------------- pipeline_error
def mk_ctx(tmp_path, usd=5.0):
    c = Ctx(out=str(tmp_path / "out"), hospital="EHRC", max_usd=usd)
    write_jsonl_atomic(c.pages_jsonl, [{"id": f"{SHA1[:16]}_0", "sha256": SHA1, "page": 0, "form_code": "X", "decided_by": "title_rule", "blank": None},
                                       {"id": f"{SHA1[:16]}_1", "sha256": SHA1, "page": 1, "form_code": None, "decided_by": "unresolved", "blank": None},
                                       {"id": f"{SHA2[:16]}_0", "sha256": SHA2, "page": 0, "form_code": "Y", "decided_by": "label", "blank": None}])
    write_jsonl_atomic(c.read_pending, [{"id": f"{SHA2[:16]}_0", "reason": "bedrock_incomplete"}, {"id": f"{SHA1[:16]}_0", "reason": "no_reader"}])
    write_jsonl_atomic(c.identity_jsonl, [{"sha256": SHA3, "error": "x"}])
    return c


def test_page_errors_only_count_what_a_model_run_failed(tmp_path):
    e = B.page_errors(mk_ctx(tmp_path))
    assert e[SHA1] == {"stages": {"classify"}, "pages": {2}} and e[SHA2] == {"stages": {"read"}, "pages": {1}} and e[SHA3]["stages"] == {"identity"}
    assert SHA1 not in B.page_errors(mk_ctx(tmp_path / "z", usd=0.0)) or "classify" not in B.page_errors(mk_ctx(tmp_path / "z2", usd=0.0)).get(SHA1, {"stages": set()})["stages"]   # no spend -> pending is expected, not an error


def test_post_records_amends_existing_and_adds_missing(tmp_path):
    c = mk_ctx(tmp_path); errs = B.page_errors(c)
    files = [{"sha256": s, "rel": f"EHRC/{BID}/{s[:2]}.pdf"} for s in (SHA1, SHA2, SHA3)]
    existing = {"sha256": SHA1, "key": SHA1, "reasons": ["R1:no_uhid"], "primary_reason": "R1:no_uhid"}
    out = B.make_post_records(errs, c, f"batch-{BID}", files, extra=[{"sha256": "e" * 64, "stage": "fetch", "error": "object_missing", "rel": "gone.pdf"}])([existing])
    by = {r["sha256"]: r for r in out}
    assert by[SHA1]["primary_reason"] == "pipeline_error" and by[SHA1]["reasons"][:2] == ["pipeline_error", "pipeline_error:classify"] and "R1:no_uhid" in by[SHA1]["reasons"]
    assert by[SHA2]["primary_reason"] == "pipeline_error" and by[SHA2]["unsure_pages"] == [1] and by[SHA2]["candidates"] == [] and by[SHA2]["hospital"] == "EHRC"
    assert by["e" * 64]["reasons"] == ["pipeline_error", "pipeline_error:fetch:object_missing"]


def test_aws_profiles_written_private_from_env(tmp_path):
    assert B.ensure_aws_profiles({}, str(tmp_path)) is False
    assert B.ensure_aws_profiles({"AWS_ACCESS_KEY_ID": "AK", "AWS_SECRET_ACCESS_KEY": "SK"}, str(tmp_path)) is True
    p = tmp_path / ".aws" / "credentials"; assert "[page-classifier]" in p.read_text() and "[bedrock]" in p.read_text()
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600 and "profile page-classifier" in (tmp_path / ".aws" / "config").read_text()


def test_same_upload_name_gets_distinct_stable_keys_and_manifest_rel_is_ignored(tmp_path):
    files = [{"sha256": SHA1, "original_name": "scan 001.pdf", "ext": "pdf", "status": "received", "rel": "Drive/Folder/a.pdf"}, {"sha256": SHA2, "original_name": "scan 001.pdf", "ext": "pdf", "status": "received", "rel": "Drive/Folder/a.pdf"}]
    inbox, mirror = world(tmp_path, files=files); m = {"batch_id": BID, "_hospital": "EHRC", "files": files}
    rows, _ = B.fetch_objects(inbox, mirror, m, str(tmp_path / "o"))
    assert len({r["rel"] for r in rows}) == 2 and all("Drive" not in r["rel"] and "_scan_001.pdf" in r["rel"] for r in rows)
    assert [r["rel"] for r in B.fetch_objects(inbox, mirror, m, str(tmp_path / "o"))[0]] == [r["rel"] for r in rows]       # stable
    assert [r["rel"] for r in B.fetch_objects(inbox, mirror, m, str(tmp_path / "o"), trust_rel=True)[0]] == ["Drive/Folder/a.pdf"] * 2
    assert B.safe_name("../../é x/y z.pdf") == "y_z.pdf"


def test_transient_download_errors_are_retried_then_object_missing(tmp_path):
    inbox, mirror = world(tmp_path); real = inbox.download; n = {"c": 0}; sl = []
    def flaky(key, dest):
        n["c"] += 1
        if n["c"] <= 2: raise ConnectionError("503")
        return real(key, dest)
    inbox.download = flaky
    m = {"batch_id": BID, "_hospital": "EHRC", "files": [{"sha256": SHA1, "original_name": "x.pdf", "ext": "pdf", "status": "received"}]}
    rows, problems = B.fetch_objects(inbox, mirror, m, str(tmp_path / "o"), sleep=sl.append)
    assert len(rows) == 1 and not problems and sl == [2.0, 6.0]
    inbox.download = lambda k, d: (_ for _ in ()).throw(ConnectionError("down"))
    rows, problems = B.fetch_objects(inbox, mirror, m, str(tmp_path / "o2"), sleep=lambda s: None)
    assert not rows and problems[0]["error"] == "object_missing"


def test_changed_file_set_reruns_from_ingest(tmp_path):
    inbox, mirror = world(tmp_path); calls = Calls(); go(tmp_path, calls, inbox, mirror)
    assert all(v == 1 for v in calls.values())
    go(tmp_path, calls, inbox, mirror); assert all(v == 1 for v in calls.values())          # same set: skipped
    m = json.loads(inbox.get(f"inbox/batches/{BID}/manifest.json")); m["files"].append({"sha256": "d" * 64, "original_name": "n.pdf", "ext": "pdf", "status": "received"})
    inbox.put(f"inbox/batches/{BID}/manifest.json", json.dumps(m)); inbox.put(f"inbox/objects/{'d' * 64}.pdf", b"%PDF new")
    rc, s = go(tmp_path, calls, inbox, mirror)
    assert rc == 0 and s["fileset_changed"] and all(v == 2 for v in calls.values()) and s["files"]["to_process"] == 3
