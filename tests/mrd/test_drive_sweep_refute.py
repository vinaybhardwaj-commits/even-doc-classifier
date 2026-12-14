"""Adversarial tests for mrd/drive_sweep.py (refuter). strict xfail = defect reproduced; plain test = property holds."""
import fcntl, functools, hashlib, json, os, stat, sys, threading, types
import pytest
from mrd import drive_sweep as ds

try:
    import googleapiclient.http  # noqa
except ImportError:
    class _MIU:
        def __init__(self, fd, mimetype=None, resumable=False): self.data = fd.read()
        def size(self): return len(self.data)
        def getbytes(self, a, b): return self.data
    _g = types.ModuleType("googleapiclient"); _h = types.ModuleType("googleapiclient.http"); _h.MediaIoBaseUpload = _MIU
    sys.modules.setdefault("googleapiclient", _g); sys.modules.setdefault("googleapiclient.http", _h)

FOLDER, SC = ds.FOLDER, ds.SHORTCUT


class HttpErr(Exception):
    """Shape of googleapiclient.errors.HttpError: status_code + reason in content."""
    def __init__(self, status, reason):
        super().__init__("<HttpError %d ... reason %s>" % (status, reason)); self.status_code = status; self.reason = reason


class Exec:
    def __init__(self, v): self.v = v
    def execute(self):
        if isinstance(self.v, Exception): raise self.v
        return self.v


class Svc:
    def __init__(self, tree, meta=None, list_errors=None, get_errors=None, update_error=None):
        self.tree, self.meta = tree, meta or {}
        self.list_errors, self.get_errors, self.update_error = list_errors or {}, get_errors or {}, update_error
        self.created, self.updated, self.media, self.pages = [], [], {}, {}
    def files(self): return self
    def list(self, q, pageToken=None, **kw):
        parent = q.split("'")[1]
        if "_RECEIPTS.csv" in q:
            return Exec({"files": [f for f in self.tree.get(parent, []) if f["name"] == "_RECEIPTS.csv"]})
        if parent in self.list_errors: return Exec(self.list_errors[parent])
        if parent in self.pages:
            pages = self.pages[parent]; i = int(pageToken or 0)
            r = {"files": pages[i]}
            if i + 1 < len(pages): r["nextPageToken"] = str(i + 1)
            return Exec(r)
        return Exec({"files": self.tree.get(parent, [])})
    def get(self, fileId, **kw):
        if fileId in self.get_errors: return Exec(self.get_errors[fileId])
        return Exec(self.meta[fileId])
    def get_media(self, fileId, **kw): return Exec(self.media.get(fileId, b""))
    def create(self, body, media_body, **kw):
        self.created.append(body); return Exec({"id": "new"})
    def update(self, fileId, media_body, **kw):
        if self.update_error: return Exec(self.update_error)
        self.updated.append(fileId); return Exec({})


class Blob:
    def __init__(self, b, name): self.b, self.name = b, name
    def upload_from_filename(self, path, **kw):
        if self.b.fail and self.name.startswith("objects/"): raise self.b.fail
        with self.b.lock:
            if kw.get("if_generation_match") == 0 and self.name in self.b.objs:
                raise type("Conflict", (Exception,), {"code": 412})("conditionNotMet")
            self.b.objs[self.name] = open(path, "rb").read()


class Bucket:
    def __init__(self, fail=None): self.objs, self.fail, self.lock = {}, fail, threading.Lock()
    def blob(self, n): return Blob(self, n)


def F(id, name, mime="application/pdf", size=10, md5="auto", **kw):
    d = {"id": id, "name": name, "mimeType": mime, "size": str(size), "modifiedTime": "2026-01-01T00:00:00Z"}
    if md5 == "auto": d["md5Checksum"] = hashlib.md5(b"%PDF-1.4 " + id.encode()).hexdigest()
    elif md5 is not None: d["md5Checksum"] = md5
    d.update(kw); return d


DOWNLOADS = []
def dl(svc, drive_id, dest):
    DOWNLOADS.append(drive_id)
    with open(dest, "wb") as f: f.write(b"%PDF-1.4 " + drive_id.encode())


def sweep(svc, bucket, home, name="inbox", root="ROOT", download=dl):
    return ds.sweep_root(name, root, {"receipts_root": "inbox"}, lambda: svc, bucket, home=str(home), download=download, log=lambda *a: None)


def no_sleep(monkeypatch):
    orig = ds.retry
    monkeypatch.setattr(ds, "retry", lambda fn, tries=5, base=1.0, sleep=None: orig(fn, tries, base, lambda s: None))


@pytest.fixture
def mainenv(tmp_path, monkeypatch):
    """main() with HOME in tmp, token 0600, two roots, fake download injected."""
    monkeypatch.setattr(ds, "HOME", str(tmp_path))
    (tmp_path / "token.json").write_text("{}"); os.chmod(tmp_path / "token.json", 0o600)
    (tmp_path / "config.json").write_text(json.dumps({"roots": {"inbox": "IN", "rcr": "RCR"}}))
    monkeypatch.setattr(ds, "sweep_root", functools.partial(ds.sweep_root, download=dl, log=lambda *a: None))
    no_sleep(monkeypatch)
    return tmp_path


# ---------------- BLOCKER ----------------
def test_foreign_receipts_file_does_not_stop_other_roots(mainenv):
    DOWNLOADS.clear()
    tree = {"IN": [F("a", "a.pdf"), F("rc", "_RECEIPTS.csv", "text/csv")], "RCR": [F("r", "r.pdf")]}
    svc = Svc(tree, update_error=HttpErr(403, "insufficientFilePermissions"))
    bucket = Bucket()
    try:
        rc = ds.main([], service_factory=lambda: svc, bucket=bucket)
    except Exception:
        rc = "crash"
    assert rc in (0, 2) and "r" in DOWNLOADS


def test_503_with_412_in_text_is_not_exists(tmp_path, monkeypatch):
    no_sleep(monkeypatch)
    err = type("ServiceUnavailable", (Exception,), {"code": 503})("503 POST .../upload?upload_id=ADPycd412xQ: backend error")
    res = sweep(Svc({"ROOT": [F("a", "a.pdf")]}), Bucket(fail=err), tmp_path)
    assert res[0]["status"] == "error"


# ---------------- MAJOR ----------------
def test_403_rate_limit_is_retried():
    calls = []
    def fn():
        calls.append(1)
        if len(calls) < 3: raise HttpErr(403, "userRateLimitExceeded")
        return "ok"
    assert ds.retry(fn, sleep=lambda s: None) == "ok"


def test_403_permission_not_retried():
    calls = []
    def fn():
        calls.append(1); raise HttpErr(403, "insufficientFilePermissions")
    with pytest.raises(HttpErr):
        ds.retry(fn, sleep=lambda s: None)
    assert len(calls) == 1


def test_subfolder_list_error_does_not_abort_root(tmp_path, monkeypatch):
    no_sleep(monkeypatch); DOWNLOADS.clear()
    svc = Svc({"ROOT": [F("a", "a.pdf"), F("bad", "Bad", FOLDER)]}, list_errors={"bad": HttpErr(404, "notFound")})
    try:
        sweep(svc, Bucket(), tmp_path)
    except Exception:
        pass
    assert "a" in DOWNLOADS


def test_revoked_token_clear_error(mainenv):
    class RefreshError(Exception): pass
    def factory(): raise RefreshError("invalid_grant: Token has been expired or revoked.")
    try:
        rc = ds.main([], service_factory=factory, bucket=Bucket())
    except Exception:
        rc = "crash"
    assert rc == 2


def test_broken_shortcut_is_recorded(tmp_path, monkeypatch):
    no_sleep(monkeypatch)
    svc = Svc({"ROOT": [F("sc", "scan.pdf", SC, shortcutDetails={"targetId": "t"})]}, get_errors={"t": HttpErr(404, "notFound")})
    assert [e["rel"] for e in ds.walk(svc, "ROOT")] == ["scan.pdf"]


def test_md5_mismatch_is_error(tmp_path):
    res = sweep(Svc({"ROOT": [F("a", "a.pdf", md5="0" * 32)]}), Bucket(), tmp_path)
    assert res[0]["status"] == "error"


def test_receipts_retried_after_failure(tmp_path, monkeypatch):
    no_sleep(monkeypatch)
    tree = {"ROOT": [F("a", "a.pdf"), F("rc", "_RECEIPTS.csv", "text/csv")]}
    svc = Svc(tree, update_error=HttpErr(500, "backendError"))
    with pytest.raises(Exception):
        sweep(svc, Bucket(), tmp_path)
    svc.update_error = None
    sweep(svc, Bucket(), tmp_path)
    assert svc.updated == ["rc"]


# ---------------- MINOR ----------------
def test_partial_manifest_line_does_not_eat_next_row(tmp_path):
    p = str(tmp_path / "m.jsonl")
    with open(p, "w") as f: f.write('{"drive_id": "x", "md5": "1", "sta')
    ds.Manifest(p).record({"drive_id": "y", "md5": "2", "status": "uploaded"})
    assert ds.Manifest(p).is_done({"drive_id": "y", "md5": "2"})


def test_multi_parent_file_processed_once(tmp_path):
    DOWNLOADS.clear()
    f = F("a", "a.pdf")
    svc = Svc({"ROOT": [f, F("s", "S", FOLDER)], "s": [dict(f)]})
    sweep(svc, Bucket(), tmp_path)
    assert DOWNLOADS.count("a") == 1


def test_no_md5_change_reprocessed(tmp_path):
    f = F("a", "a.bin", "application/octet-stream", md5=None)
    svc = Svc({"ROOT": [f]})
    sweep(svc, Bucket(), tmp_path)
    f["modifiedTime"] = "2026-02-01T00:00:00Z"; f["size"] = "99"
    assert len(sweep(svc, Bucket(), tmp_path)) == 1


def test_state_not_world_readable(tmp_path):
    home = tmp_path / "h"
    old = os.umask(0o022)
    try:
        sweep(Svc({"ROOT": [F("a", "a.pdf")]}), Bucket(), home)
    finally:
        os.umask(old)
    assert not (os.stat(home / "inbox.jsonl").st_mode & 0o077) or not (os.stat(home).st_mode & 0o077)


def test_stale_tmp_cleaned(tmp_path):
    os.makedirs(tmp_path / "tmp"); (tmp_path / "tmp" / "dl_stale").write_bytes(b"%PDF phi")
    sweep(Svc({"ROOT": []}), Bucket(), tmp_path)
    assert not (tmp_path / "tmp" / "dl_stale").exists()


# ---------------- properties that hold ----------------
def test_pagination_followed(tmp_path):
    svc = Svc({}); svc.pages["ROOT"] = [[F("a", "a.pdf")], [F("b", "b.pdf")], [F("c", "c.pdf")]]
    assert sorted(e["drive_id"] for e in ds.walk(svc, "ROOT")) == ["a", "b", "c"]


def test_zero_byte_file_uploaded_as_empty(tmp_path):
    def empty(svc, i, d): open(d, "wb").close()
    res = sweep(Svc({"ROOT": [F("z", "z.pdf", size=0, md5=hashlib.md5(b"").hexdigest())]}), Bucket(), tmp_path, download=empty)
    assert res[0]["status"] == "uploaded" and res[0]["kind"] == "empty"


def test_tmp_removed_on_upload_failure(tmp_path, monkeypatch):
    no_sleep(monkeypatch)
    res = sweep(Svc({"ROOT": [F("a", "a.pdf")]}), Bucket(fail=type("E", (Exception,), {"code": 500})("x")), tmp_path)
    assert res[0]["status"] == "error" and os.listdir(tmp_path / "tmp") == []


def test_over_1gb_skipped_without_download(tmp_path):
    DOWNLOADS.clear()
    res = sweep(Svc({"ROOT": [F("big", "big.pdf", size=1_000_000_001)]}), Bucket(), tmp_path)
    assert res[0]["reason"] == "too_large" and DOWNLOADS == []


def test_lock_held_exits_zero(mainenv):
    with open(os.path.join(str(mainenv), "sweep.lock"), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert ds.main([], service_factory=lambda: 1 / 0, bucket=Bucket()) == 0


def test_shortcut_folder_cycle_terminates():
    svc = Svc({"ROOT": [F("s", "S", FOLDER)], "s": [F("sc", "loop", SC, shortcutDetails={"targetId": "ROOT"})]},
              meta={"ROOT": F("ROOT", "root", FOLDER)})
    assert list(ds.walk(svc, "ROOT")) == []


# ================= round 2: parallel walk + copy-while-listing (16e1b37) =================
import random, time as _time


class SlowSvc(Svc):
    """Random latency on every list/get so walker and copy threads interleave."""
    def list(self, q, **kw):
        _time.sleep(random.random() * 0.003); return Svc.list(self, q, **kw)
    def get(self, fileId, **kw):
        _time.sleep(random.random() * 0.003); return Svc.get(self, fileId, **kw)


def _big_tree():
    tree, meta, ids = {"ROOT": []}, {}, set()
    for i in range(40):
        fid = "d%d" % i
        tree["ROOT" if i < 8 else "d%d" % (i % 8)].append(F(fid, "D%d" % i, FOLDER))
        tree.setdefault(fid, [])
        for j in range(12):
            x = "f%d_%d" % (i, j); ids.add(x); tree[fid].append(F(x, x + ".pdf"))
    tree["d39"].append(dict(F("f0_0", "f0_0.pdf")))                              # multi-parent file
    tree["d38"].append(F("scf", "lnk", SC, shortcutDetails={"targetId": "d5"}))  # shortcut to folder in tree
    tree["d37"].append(F("scx", "lnk.pdf", SC, shortcutDetails={"targetId": "f1_1"}))  # shortcut to file in tree
    tree["d36"].append(F("loop", "up", SC, shortcutDetails={"targetId": "ROOT"}))      # cycle
    meta.update({"d5": F("d5", "D5", FOLDER), "f1_1": F("f1_1", "f1_1.pdf"), "ROOT": F("ROOT", "r", FOLDER)})
    return tree, meta, ids


@pytest.mark.parametrize("seed", range(6))
def test_parallel_walk_every_file_exactly_once(tmp_path, seed):
    random.seed(seed); DOWNLOADS.clear()
    tree, meta, ids = _big_tree()
    res = sweep(SlowSvc(tree, meta), Bucket(), tmp_path / str(seed), name="rcr")
    assert sorted(DOWNLOADS) == sorted(ids) and len(res) == len(ids)
    assert {r["status"] for r in res} == {"uploaded"}
    assert sweep(SlowSvc(tree, meta), Bucket(), tmp_path / str(seed), name="rcr") == []   # incremental: nothing re-done


def test_page2_list_failure_loses_nothing_permanently(tmp_path, monkeypatch):
    no_sleep(monkeypatch); DOWNLOADS.clear()
    svc = Svc({}); svc.pages["ROOT"] = [[F("a", "a.pdf")], [F("b", "b.pdf")]]
    orig = svc.list
    def flaky(q, pageToken=None, **kw):
        if pageToken == "1" and flaky.fail: return Exec(HttpErr(404, "notFound"))
        return orig(q, pageToken=pageToken, **kw)
    flaky.fail = True; svc.list = flaky
    sweep(svc, Bucket(), tmp_path, name="rcr")
    flaky.fail = False
    sweep(svc, Bucket(), tmp_path, name="rcr")
    assert sorted(DOWNLOADS) == ["a", "b"]


def test_refresh_error_in_copy_worker_exits_2(mainenv):
    class RefreshError(Exception): pass
    def boom(svc, i, d): raise RefreshError("invalid_grant")
    svc = Svc({"IN": [F("a", "a.pdf")], "RCR": [F("r", "r.pdf")]})
    import functools as _ft
    ds_sweep = ds.sweep_root.func if isinstance(ds.sweep_root, _ft.partial) else ds.sweep_root
    mp = pytest.MonkeyPatch(); mp.setattr(ds, "sweep_root", _ft.partial(ds_sweep, download=boom, log=lambda *a: None))
    try:
        assert ds.main([], service_factory=lambda: svc, bucket=Bucket()) == 2
    finally:
        mp.undo()


def test_foreign_receipts_rows_kept_in_outbox(tmp_path, monkeypatch):
    no_sleep(monkeypatch)
    svc = Svc({"ROOT": [F("a", "a.pdf"), F("rc", "_RECEIPTS.csv", "text/csv")]}, update_error=HttpErr(403, "insufficientFilePermissions"))
    for _ in range(2):
        with pytest.raises(HttpErr): sweep(svc, Bucket(), tmp_path)
    rows = ds.Outbox(str(tmp_path / "inbox.receipts.jsonl")).pending()
    assert len(rows) == 1 and rows[0][1] == "a.pdf"
    assert oct(os.stat(tmp_path / "inbox.receipts.jsonl").st_mode & 0o777) == "0o600"


@pytest.mark.xfail(strict=True, reason="MINOR: root folder unreachable (404/403/network) -> logged, but sweep_root returns "
                   "normally and main exits 0; launchd/monitoring sees success")
def test_root_listing_failure_nonzero_exit(mainenv):
    svc = Svc({"RCR": []}, list_errors={"IN": HttpErr(404, "notFound")})
    assert ds.main([], service_factory=lambda: svc, bucket=Bucket()) != 0


@pytest.mark.xfail(strict=True, reason="MINOR: crash after _RECEIPTS.csv update but before outbox.clear() -> rows appended "
                   "twice next run (duplicates, not loss)")
def test_receipts_not_duplicated_after_crash_before_clear(tmp_path, monkeypatch):
    svc = Svc({"ROOT": [F("a", "a.pdf"), F("rc", "_RECEIPTS.csv", "text/csv")]})
    def die(self): raise KeyboardInterrupt
    monkeypatch.setattr(ds.Outbox, "clear", die)
    with pytest.raises(KeyboardInterrupt): sweep(svc, Bucket(), tmp_path)
    monkeypatch.undo()
    sweep(svc, Bucket(), tmp_path)
    assert svc.updated == ["rc"]


def test_real_google_error_classification():
    errors = pytest.importorskip("googleapiclient.errors"); httplib2 = pytest.importorskip("httplib2")
    from google.auth.exceptions import RefreshError
    def he(status, reason, msg):
        body = json.dumps({"error": {"code": status, "message": msg, "errors": [{"reason": reason, "message": msg}]}}).encode()
        return errors.HttpError(httplib2.Response({"status": status}), body)
    assert ds._retriable(he(403, "userRateLimitExceeded", "User Rate Limit Exceeded"))
    assert ds._retriable(he(403, "rateLimitExceeded", "Rate Limit Exceeded"))
    assert not ds._retriable(he(403, "insufficientFilePermissions", "The user does not have sufficient permissions"))
    assert not ds._retriable(he(404, "notFound", "File not found"))
    assert ds.is_precondition(he(412, "conditionNotMet", "Precondition Failed"))
    assert ds.is_refresh_error(RefreshError("invalid_grant"))
    gexc = pytest.importorskip("google.api_core.exceptions")
    assert ds.is_precondition(gexc.PreconditionFailed("x"))
    assert not ds.is_precondition(gexc.ServiceUnavailable("upload_id=ab412cd"))
