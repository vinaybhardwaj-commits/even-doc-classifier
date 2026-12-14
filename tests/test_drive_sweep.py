import hashlib, json, os, types
import sys, threading
import pytest
from mrd import drive_sweep as ds

try:
    import googleapiclient.http  # noqa
except ImportError:  # minimal stand-in so tests run without Google libs
    class _MIU:
        def __init__(self, fd, mimetype=None, resumable=False): self.data = fd.read()
        def size(self): return len(self.data)
        def getbytes(self, a, b): return self.data
    _g = types.ModuleType("googleapiclient"); _h = types.ModuleType("googleapiclient.http"); _h.MediaIoBaseUpload = _MIU
    sys.modules.update({"googleapiclient": _g, "googleapiclient.http": _h})

FOLDER, SC, GDOC = ds.FOLDER, ds.SHORTCUT, "application/vnd.google-apps.document"


class Exec:
    def __init__(self, v): self.v = v
    def execute(self): return self.v


class FakeSvc:
    def __init__(self, tree, meta):
        self.tree, self.meta, self.created, self.updated, self.media = tree, meta, [], [], {}
    def files(self): return self
    def list(self, q, **kw):
        parent = q.split("'")[1]
        if "_RECEIPTS.csv" in q:
            return Exec({"files": [f for f in self.tree.get(parent, []) if f["name"] == "_RECEIPTS.csv"]})
        return Exec({"files": self.tree.get(parent, [])})
    def get(self, fileId, **kw): return Exec(self.meta[fileId])
    def get_media(self, fileId, **kw): return Exec(self.media.get(fileId, b""))
    def create(self, body, media_body, **kw):
        self.created.append((body, media_body.getbytes(0, media_body.size()))); return Exec({"id": "new"})
    def update(self, fileId, media_body, **kw):
        self.updated.append((fileId, media_body.getbytes(0, media_body.size()))); return Exec({})


class Blob:
    def __init__(self, b, name): self.b, self.name = b, name
    def upload_from_filename(self, path, **kw):
        with self.b.lock:
            if kw.get("if_generation_match") == 0 and self.name in self.b.objs and self.name.startswith("objects/"):
                raise type("Conflict", (Exception,), {"code": 412})("conditionNotMet")
            self.b.objs[self.name] = open(path, "rb").read()


class Bucket:
    def __init__(self): self.objs = {}; self.lock = threading.Lock()
    def blob(self, n): return Blob(self, n)


def F(id, name, mime="application/pdf", size=10, md5=None, **kw):
    d = {"id": id, "name": name, "mimeType": mime, "size": str(size), "md5Checksum": md5 or hashlib.md5(b"%PDF-1.4 " + id.encode()).hexdigest(), "modifiedTime": "2026-01-01T00:00:00Z"}
    d.update(kw); return d


CONTENT = {}
def fake_download(svc, drive_id, dest):
    open(dest, "wb").write(CONTENT.get(drive_id, b"%PDF-1.4 " + drive_id.encode()))


@pytest.fixture
def env(tmp_path):
    tree = {
        "ROOT": [F("a", "scan1.pdf"), F("sub", "Sub", FOLDER), F("g", "Doc", GDOC), F("h1", "_RECEIPTS_old.csv", "text/csv"),
                 F("h2", "README - x.txt"), F("h3", ".DS_Store"),
                 F("sc", "link.pdf", SC, shortcutDetails={"targetId": "t", "targetMimeType": "application/pdf"})],
        "sub": [F("b", "scan2.PDF"), F("deep", "Deep", FOLDER)],
        "deep": [F("c", "x.png")],
    }
    meta = {"t": F("t", "target.pdf")}
    svc = FakeSvc(tree, meta)
    return types.SimpleNamespace(svc=svc, bucket=Bucket(), home=str(tmp_path), cfg={"receipts_root": "inbox"}, tree=tree)


def run(env, name="inbox", dry=False):
    return ds.sweep_root(name, "ROOT", env.cfg, lambda: env.svc, env.bucket, dry_run=dry, home=env.home, download=fake_download, log=lambda *a: None)


def test_walk_nested_shortcut_native_housekeeping(env):
    es = {e["rel"]: e for e in ds.walk(env.svc, "ROOT")}
    assert set(es) == {"scan1.pdf", "Sub/scan2.PDF", "Sub/Deep/x.png", "Doc", "link.pdf"}
    assert es["Doc"]["skip"] == "google_native"
    assert es["link.pdf"]["drive_id"] == "t"


def test_upload_layout_and_manifest(env):
    res = run(env)
    by = {r["rel"]: r for r in res}
    r = by["Sub/scan2.PDF"]
    sha = hashlib.sha256(b"%PDF-1.4 b").hexdigest()
    assert r["status"] == "uploaded" and r["object"] == "objects/%s.pdf" % sha and r["kind"] == "pdf"
    assert by["Doc"]["status"] == "skipped" and by["Doc"]["reason"] == "google_native"
    assert "manifest/sweep_inbox.jsonl" in env.bucket.objs
    assert not os.listdir(os.path.join(env.home, "tmp"))


def test_incremental_skip_and_changed_md5(env):
    run(env)
    assert run(env) == []
    env.tree["ROOT"][0]["md5Checksum"] = "changed"
    res = run(env)
    assert [r["rel"] for r in res] == ["scan1.pdf"]


def test_412_is_exists(env):
    same = b"%PDF same"
    CONTENT["a"] = CONTENT["b"] = same
    env.tree["ROOT"][0]["md5Checksum"] = env.tree["sub"][0]["md5Checksum"] = hashlib.md5(same).hexdigest()
    res = {r["rel"]: r["status"] for r in run(env)}
    CONTENT.clear()
    assert sorted([res["scan1.pdf"], res["Sub/scan2.PDF"]]) == ["exists", "uploaded"]  # which thread wins is a race


def test_receipts_only_inbox(env):
    run(env)
    assert len(env.svc.created) == 1
    body, data = env.svc.created[0]
    lines = data.decode().splitlines()
    assert body["name"] == "_RECEIPTS.csv" and lines[0] == "received_ist,file,size_mb,real_type,result"
    assert any("scan1.pdf" in l and l.endswith("received") for l in lines)
    assert any(l.startswith(tuple("2")) and "Doc" in l and "not accepted" in l for l in lines[1:])
    env.svc.created.clear()
    env2 = types.SimpleNamespace(**{**env.__dict__, "home": env.home + "/x"})
    run(env2, name="rcr")
    assert env.svc.created == [] and env.svc.updated == []


def test_receipts_update_existing(env):
    env.tree["ROOT"].append(F("rc", "_RECEIPTS.csv", "text/csv"))
    env.svc.media["rc"] = b"received_ist,file,size_mb,real_type,result\nold,row,1,pdf,received\n"
    run(env)
    fid, data = env.svc.updated[0]
    assert fid == "rc" and data.decode().startswith("received_ist,file,size_mb,real_type,result\nold,row")


def test_failed_gets_retry_row_and_not_done(env):
    def bad(svc, i, d): raise RuntimeError("boom")
    res = ds.sweep_root("inbox", "ROOT", env.cfg, lambda: env.svc, env.bucket, home=env.home, download=bad, log=lambda *a: None)
    assert any(r["status"] == "error" for r in res)
    assert "failed, will retry" in env.svc.created[0][1].decode()
    assert len(run(env)) >= 4


def test_dry_run_downloads_nothing(env):
    def boom(*a): raise AssertionError("downloaded")
    out = ds.sweep_root("inbox", "ROOT", env.cfg, lambda: env.svc, env.bucket, dry_run=True, home=env.home, download=boom, log=lambda *a: None)
    assert out == [] and env.bucket.objs == {}


def test_permission_refusal(tmp_path, monkeypatch):
    t = tmp_path / "token.json"; t.write_text("{}"); os.chmod(t, 0o644)
    with pytest.raises(ds.SweepError):
        ds.check_token_perms(str(t))
    os.chmod(t, 0o600); ds.check_token_perms(str(t))
    monkeypatch.setattr(ds, "HOME", str(tmp_path)); os.chmod(t, 0o644)
    assert ds.main([]) == 2


def test_retry_backoff_on_429():
    calls = []
    class E(Exception): status_code = 429
    def fn():
        calls.append(1)
        if len(calls) < 3: raise E()
        return "ok"
    assert ds.retry(fn, sleep=lambda s: None) == "ok" and len(calls) == 3


def test_workers_config_and_progress_every_100(tmp_path):
    tree = {"ROOT": [F("f%03d" % i, "f%03d.pdf" % i) for i in range(205)]}
    lines = []; seen = set(); lock = threading.Lock(); peak = [0]
    svc = FakeSvc(tree, {})
    def slow(s, i, d):
        with lock: seen.add(threading.current_thread().name)
        fake_download(s, i, d)
    ds.sweep_root("rcr", "ROOT", {"workers": 3}, lambda: svc, Bucket(), home=str(tmp_path), download=slow, log=lines.append)
    assert len(seen) <= 3
    prog = [l for l in lines if "MB/s" in l]
    assert len(prog) == 2 and "100 files" in prog[0] and "200 files" in prog[1]


def test_copy_starts_before_walk_finishes(tmp_path):
    """A file in the root is copied while a sibling folder listing is still blocked."""
    gate = threading.Event(); copied = threading.Event()
    tree = {"ROOT": [F("a", "a.pdf"), F("slow", "Slow", FOLDER)], "slow": [F("b", "b.pdf")]}
    svc = FakeSvc(tree, {})
    orig = svc.list
    def list_(q, **kw):
        if "'slow'" in q: assert copied.wait(5); 
        return orig(q, **kw)
    svc.list = list_
    def dl_(s, i, d):
        fake_download(s, i, d)
        if i == "a": copied.set()
    res = ds.sweep_root("rcr", "ROOT", {}, lambda: svc, Bucket(), home=str(tmp_path), download=dl_, log=lambda *a: None)
    assert sorted(r["rel"] for r in res) == ["Slow/b.pdf", "a.pdf"]
