"""Drive API sweeper: copies new files from Drive folders into GCS (objects/<sha256><ext>),
same layout/manifest rows as mrd/mirror.py, and appends receipts to _RECEIPTS.csv in the inbox folder.
Runs hourly on an always-on Mac (Python 3.9). Google libraries are imported lazily so tests can mock them."""
import argparse, csv, datetime, fcntl, hashlib, io, json, mimetypes, os, queue, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor

HOME = os.path.expanduser(os.environ.get("MRD_SWEEP_HOME", "~/.mrd-sweep"))
SCOPES = ["https://www.googleapis.com/auth/drive.readonly",
          "https://www.googleapis.com/auth/drive.file",
          "https://www.googleapis.com/auth/devstorage.read_write"]
MAX_BYTES = 1_000_000_000
FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
GOOGLE_NATIVE_PREFIX = "application/vnd.google-apps."
RECEIPTS_NAME = "_RECEIPTS.csv"
FIELDS = "nextPageToken, files(id,name,mimeType,size,md5Checksum,modifiedTime,parents,shortcutDetails(targetId,targetMimeType))"
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

MAGIC = [(b"%PDF", "pdf"), (b"\xff\xd8\xff", "jpeg"), (b"\x89PNG", "png"), (b"II*\x00", "tiff"), (b"MM\x00*", "tiff"),
         (b"PK\x03\x04", "zip_or_office"), (b"GIF8", "gif"), (b"BM", "bmp"), (b"\xd0\xcf\x11\xe0", "ole_office"), (b"Rar!", "rar"), (b"7z\xbc\xaf", "7z")]


def sniff(head):  # copied from mirror.py
    if len(head) >= 132 and head[128:132] == b"DICM": return "dicom"
    if head[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1"): return "heic"
    if head[4:8] == b"ftyp": return "mp4_like"
    for m, k in MAGIC:
        if head.startswith(m): return k
    return "unknown" if head else "empty"


class SweepError(Exception):
    pass


def check_token_perms(path):
    if not os.path.exists(path):
        raise SweepError("token file missing: %s" % path)
    mode = os.stat(path).st_mode & 0o777
    if mode & 0o077:
        raise SweepError("refusing to run: %s is group/world accessible (mode %o); chmod 600" % (path, mode))


def load_config(path=None):
    with open(path or os.path.join(HOME, "config.json")) as f:
        c = json.load(f)
    c.setdefault("receipts_root", "inbox")
    c.setdefault("bucket", "clinical-infra-mrd-drive-mirror")
    c.setdefault("project", "clinical-infra")
    return c


# ---------- retry ----------
def _status(e):
    for a in ("status_code", "code"):
        v = getattr(e, a, None)
        if isinstance(v, int): return v
    resp = getattr(e, "resp", None)
    s = getattr(resp, "status", None)
    try: return int(s)
    except (TypeError, ValueError): return None


def is_precondition(e):
    s = _status(e)
    if s is not None: return s == 412  # trust a known status; never match "412" in free text
    return "conditionNotMet" in repr(e)


def is_refresh_error(e):
    return type(e).__name__ == "RefreshError"


def _retriable(e):
    s = _status(e)
    if s == 429 or (s is not None and 500 <= s < 600): return True
    if s == 403:  # Drive's normal throttle; permission 403s are not retried
        txt = (str(getattr(e, "reason", "")) + repr(e)).lower()
        return "ratelimit" in txt
    return False


def retry(fn, tries=5, base=1.0, sleep=time.sleep):
    for i in range(tries):
        try:
            return fn()
        except Exception as e:
            if i == tries - 1 or not _retriable(e):
                raise
            sleep(base * (2 ** i))


# ---------- Drive walk ----------
def _list(svc, folder_id):
    token = None
    while True:
        r = retry(lambda: svc.files().list(
            q="'%s' in parents and trashed=false" % folder_id, fields=FIELDS, pageSize=1000,
            supportsAllDrives=True, includeItemsFromAllDrives=True, pageToken=token).execute())
        for f in r.get("files", []): yield f
        token = r.get("nextPageToken")
        if not token: return


def housekeeping(name):
    return name.startswith("_RECEIPTS") or name.startswith("README - ") or name.startswith(".")


class WalkState:
    """Dedup across the whole root: folders (cycles) and files (multi-parent / shortcut to a file seen already)."""
    def __init__(self, root_id):
        self.lock = threading.Lock(); self.folders = set([root_id]); self.files = set()

    def new_folder(self, fid):
        with self.lock:
            if fid in self.folders: return False
            self.folders.add(fid); return True

    def new_file(self, fid):
        with self.lock:
            if fid in self.files: return False
            self.files.add(fid); return True


def version_key(md5, mtime, size):
    return md5 or "%s|%s" % (mtime, size)


def make_entry(f, rel, **extra):
    e = {"rel": rel, "drive_id": f["id"], "name": f.get("name", ""), "mime": f.get("mimeType"),
         "size": int(f.get("size") or 0), "md5": f.get("md5Checksum"), "mtime": f.get("modifiedTime")}
    e["ver"] = version_key(e["md5"], e["mtime"], e["size"])
    e.update(extra); return e


def expand(svc, folder_id, prefix, state):
    """List one folder. Returns (entries, subfolders[(id, prefix)])."""
    entries, subs = [], []
    for f in _list(svc, folder_id):
        name = f.get("name", "")
        if housekeeping(name): continue
        rel = prefix + name
        if f.get("mimeType") == SHORTCUT:
            tid = (f.get("shortcutDetails") or {}).get("targetId")
            try:
                if not tid: raise ValueError("shortcut without target")
                f = retry(lambda: svc.files().get(fileId=tid, supportsAllDrives=True,
                          fields="id,name,mimeType,size,md5Checksum,modifiedTime,parents").execute())
            except Exception as ex:
                if is_refresh_error(ex): raise
                entries.append(make_entry(dict(f, size=0, md5Checksum=None), rel, fail="broken_shortcut"))
                continue
        if f.get("mimeType") == FOLDER:
            if state.new_folder(f["id"]): subs.append((f["id"], rel + "/"))
            continue
        if not state.new_file(f["id"]): continue
        e = make_entry(f, rel)
        e["name"] = name
        if (f.get("mimeType") or "").startswith(GOOGLE_NATIVE_PREFIX): e["skip"] = "google_native"
        elif e["size"] > MAX_BYTES: e["skip"] = "too_large"
        entries.append(e)
    return entries, subs


def walk(svc, root_id):
    """Sequential walk (generator). sweep_root uses the parallel walker built on the same expand()."""
    state = WalkState(root_id); stack = [(root_id, "")]
    while stack:
        fid, prefix = stack.pop()
        entries, subs = expand(svc, fid, prefix, state)
        stack.extend(subs)
        for e in entries: yield e


# ---------- manifest / outbox ----------
def _open_private(path):
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    os.close(fd); os.chmod(path, 0o600)


def _fix_partial_line(path):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() == 0: return
        f.seek(-1, os.SEEK_END)
        if f.read(1) == b"\n": return
    with open(path, "ab") as f: f.write(b"\n")  # interrupted write: isolate the partial line


class Manifest:
    def __init__(self, path):
        self.path = path; self.done = set(); self.errored = set(); self.lock = threading.Lock()
        _open_private(path); _fix_partial_line(path)
        for line in open(path):
            try:
                r = json.loads(line)
                k = (r.get("drive_id"), r.get("ver", r.get("md5")))
                if r.get("status") in ("uploaded", "exists", "skipped"): self.done.add(k)
                elif r.get("status") == "error": self.errored.add(k)
            except Exception:
                pass

    @staticmethod
    def key(e): return (e["drive_id"], e.get("ver", e.get("md5")))

    def is_done(self, e): return self.key(e) in self.done

    def record(self, r):
        """Returns True if this is the first failure for this file version (so a receipt row is warranted)."""
        k = (r.get("drive_id"), r.get("ver", r.get("md5")))
        with self.lock:
            first = True
            if r.get("status") == "error":
                first = k not in self.errored; self.errored.add(k)
            with open(self.path, "a") as f: f.write(json.dumps(r) + "\n")
            if r.get("status") in ("uploaded", "exists", "skipped"): self.done.add(k)
            return first


class Outbox:
    """Receipt rows persisted until they are appended to _RECEIPTS.csv, so a failed append is retried next run."""
    def __init__(self, path):
        self.path = path; self.lock = threading.Lock(); _open_private(path)

    def add(self, rows):
        with self.lock, open(self.path, "a") as f:
            for r in rows: f.write(json.dumps(r) + "\n")

    def pending(self):
        with self.lock:
            out = []
            for line in open(self.path):
                try: out.append(json.loads(line))
                except Exception: pass
            return out

    def clear(self):
        with self.lock: open(self.path, "w").close()


# ---------- copy ----------
def download_to(svc, drive_id, dest):
    from googleapiclient.http import MediaIoBaseDownload
    with open(dest, "wb") as fh:
        dl = MediaIoBaseDownload(fh, svc.files().get_media(fileId=drive_id, supportsAllDrives=True), chunksize=16 << 20)
        done = False
        while not done:
            _, done = retry(dl.next_chunk)


def process(e, svc, bucket, tmpdir, download=download_to):
    base = {"rel": e["rel"], "drive_id": e["drive_id"], "md5": e["md5"], "ver": e["ver"], "size": e["size"], "mtime": e["mtime"]}
    if e.get("fail"):
        return dict(base, status="error", error=e["fail"])
    if e.get("skip"):
        return dict(base, status="skipped", reason=e["skip"])
    ext = os.path.splitext(e["name"])[1].lower()
    fd, tmp = tempfile.mkstemp(dir=tmpdir, prefix="dl_"); os.close(fd)
    try:
        download(svc, e["drive_id"], tmp)
        h = hashlib.sha256(); m = hashlib.md5(); head = b""
        with open(tmp, "rb") as f:
            for chunk in iter(lambda: f.read(8 << 20), b""):
                if not head: head = chunk[:256]
                h.update(chunk); m.update(chunk)
        if e["md5"] and m.hexdigest() != e["md5"]:
            return dict(base, status="error", error="md5_mismatch")
        sha = h.hexdigest(); kind = sniff(head)
        name = "objects/%s%s" % (sha, ext)
        blob = bucket.blob(name)
        ctype = mimetypes.guess_type(e["name"])[0] or "application/octet-stream"
        try:
            retry(lambda: blob.upload_from_filename(tmp, content_type=ctype, if_generation_match=0, timeout=600))
            status = "uploaded"
        except Exception as ex:
            if not is_precondition(ex): raise
            status = "exists"
        return dict(base, kind=kind, sha256=sha, object=name, status=status)
    except Exception as ex:
        if is_refresh_error(ex): raise
        return dict(base, status="error", error=repr(ex)[:300])
    finally:
        try: os.unlink(tmp)
        except OSError: pass


# ---------- receipts ----------
def receipt_result(r):
    return {"uploaded": "received", "exists": "already held", "skipped": "not accepted"}.get(r["status"], "failed, will retry")


def receipt_row(r):
    now = datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    return [now, r["rel"], "%.2f" % (r["size"] / 1048576.0), r.get("kind") or "n/a", receipt_result(r)]


def append_receipts(svc, folder_id, rows):
    from googleapiclient.http import MediaIoBaseUpload
    if not rows: return
    res = retry(lambda: svc.files().list(q="'%s' in parents and name='%s' and trashed=false" % (folder_id, RECEIPTS_NAME),
                fields="files(id)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute())
    files = res.get("files", [])
    out = io.StringIO(); w = csv.writer(out, lineterminator="\n")
    existing = b""
    if files:
        existing = retry(lambda: svc.files().get_media(fileId=files[0]["id"], supportsAllDrives=True).execute())
    else:
        w.writerow(["received_ist", "file", "size_mb", "real_type", "result"])
    for r in rows: w.writerow(r)
    data = existing + out.getvalue().encode("utf-8")
    media = MediaIoBaseUpload(io.BytesIO(data), mimetype="text/csv", resumable=False)
    if files:
        retry(lambda: svc.files().update(fileId=files[0]["id"], media_body=media, supportsAllDrives=True).execute())
    else:
        retry(lambda: svc.files().create(body={"name": RECEIPTS_NAME, "parents": [folder_id], "mimeType": "text/csv"},
                                         media_body=media, supportsAllDrives=True, fields="id").execute())


# ---------- run ----------
WALKERS = 16


def sweep_root(name, root_id, cfg, service_factory, bucket, dry_run=False, home=None, download=download_to, log=print):
    home = home or HOME
    os.makedirs(home, mode=0o700, exist_ok=True); os.chmod(home, 0o700)
    tmpdir = os.path.join(home, "tmp"); os.makedirs(tmpdir, mode=0o700, exist_ok=True)
    for stale in os.listdir(tmpdir):  # PHI left by a killed run (the lock guarantees no other run is live)
        if stale.startswith("dl_"):
            try: os.unlink(os.path.join(tmpdir, stale))
            except OSError: pass
    workers = max(1, int(cfg.get("workers", 8)))
    man = Manifest(os.path.join(home, "%s.jsonl" % name))
    with_receipts = (name == cfg.get("receipts_root")) and not dry_run
    outbox = Outbox(os.path.join(home, "%s.receipts.jsonl" % name)) if with_receipts else None
    local = threading.local()
    def svc():
        if not hasattr(local, "s"): local.s = service_factory()
        return local.s
    svc()  # fail fast (clear error) if credentials cannot be built
    state = WalkState(root_id)
    pool = ThreadPoolExecutor(workers)
    futs = []; fatal = []; dry = []
    stats = {}; prog = {"n": 0, "bytes": 0}; plock = threading.Lock(); t0 = time.time()

    def work(e):
        r = process(e, svc(), bucket, tmpdir, download)
        first = man.record(r)
        if outbox is not None and (r["status"] != "error" or first): outbox.add([receipt_row(r)])
        with plock:
            stats[r["status"]] = stats.get(r["status"], 0) + 1
            prog["n"] += 1; prog["bytes"] += r["size"] if r["status"] in ("uploaded", "exists") else 0
            if prog["n"] % 100 == 0:
                el = max(time.time() - t0, 1e-6)
                log("%s: %d files %s, %.2f MB/s" % (name, prog["n"], dict(stats), prog["bytes"] / 1e6 / el))
        return r

    q = queue.Queue(); q.put((root_id, ""))
    def walker():
        while True:
            item = q.get()
            if item is None: q.task_done(); return
            fid, prefix = item
            try:
                entries, subs = expand(svc(), fid, prefix, state)
                for s in subs: q.put(s)
                for e in entries:
                    if man.is_done(e): continue
                    if dry_run: dry.append(e)
                    else: futs.append(pool.submit(work, e))
            except Exception as ex:
                if is_refresh_error(ex): fatal.append(ex)
                else:
                    log("%s: listing failed for folder %s%s: %r" % (name, prefix, fid, ex))
                    man.record({"rel": prefix, "drive_id": fid, "ver": None, "md5": None, "size": 0, "mtime": None,
                                "status": "error", "error": "list: " + repr(ex)[:200]})
            finally:
                q.task_done()
    ws = [threading.Thread(target=walker, daemon=True) for _ in range(WALKERS)]
    for w in ws: w.start()
    q.join()
    for _ in ws: q.put(None)
    for w in ws: w.join()
    results = [f.result() for f in list(futs)] if not fatal else []
    pool.shutdown(wait=True)
    if fatal: raise fatal[0]
    if dry_run:
        for e in dry: log("  would copy %s (%d bytes)%s" % (e["rel"], e["size"], " [skip: %s]" % (e.get("skip") or e.get("fail")) if (e.get("skip") or e.get("fail")) else ""))
        log("%s: %d would be copied" % (name, len(dry)))
        return []
    log("%s: done, %d processed %s" % (name, len(results), stats))
    if bucket is not None:
        try:
            retry(lambda: bucket.blob("manifest/sweep_%s.jsonl" % name).upload_from_filename(man.path, content_type="application/x-ndjson"))
        except Exception as ex:
            log("%s: manifest upload failed (will retry next run): %r" % (name, ex))
    if outbox is not None:
        rows = outbox.pending()
        if rows:
            append_receipts(svc(), root_id, rows)  # raises on failure; rows stay in the outbox for the next run
            outbox.clear()
    return results


def build_service():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(os.path.join(HOME, "token.json"), SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def build_bucket(cfg):
    from google.oauth2.credentials import Credentials
    from google.cloud import storage
    creds = Credentials.from_authorized_user_file(os.path.join(HOME, "token.json"), SCOPES)
    return storage.Client(project=cfg["project"], credentials=creds).bucket(cfg["bucket"])


def main(argv=None, service_factory=None, bucket=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--once-root", metavar="NAME")
    a = ap.parse_args(argv)
    os.makedirs(HOME, exist_ok=True)
    lockf = open(os.path.join(HOME, "sweep.lock"), "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another sweep is running; exiting"); return 0
    try:
        check_token_perms(os.path.join(HOME, "token.json"))
        cfg = load_config()
        roots = cfg["roots"]
        if a.once_root:
            if a.once_root not in roots: raise SweepError("unknown root %s" % a.once_root)
            roots = {a.once_root: roots[a.once_root]}
        service_factory = service_factory or build_service
        if bucket is None and not a.dry_run: bucket = build_bucket(cfg)
        rc = 0
        for n, rid in roots.items():
            print(time.strftime("%H:%M:%S"), "sweeping", n, flush=True)
            try:
                sweep_root(n, rid, cfg, service_factory, bucket, dry_run=a.dry_run)
            except Exception as e:
                if is_refresh_error(e):
                    print("ERROR: Google refused the refresh token (expired or revoked); rotate token.json per the runbook", file=sys.stderr)
                    return 2
                print("ERROR sweeping %s: %r (other roots continue)" % (n, e), file=sys.stderr); rc = 2
        return rc
    except SweepError as e:
        print("ERROR:", e, file=sys.stderr); return 2
    finally:
        lockf.close()


if __name__ == "__main__":
    sys.exit(main())
