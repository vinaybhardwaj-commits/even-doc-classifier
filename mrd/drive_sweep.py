"""Drive API sweeper: copies new files from Drive folders into GCS (objects/<sha256><ext>),
same layout/manifest rows as mrd/mirror.py, and appends receipts to _RECEIPTS.csv in the inbox folder.
Runs hourly on an always-on Mac (Python 3.9). Google libraries are imported lazily so tests can mock them."""
import argparse, csv, datetime, fcntl, hashlib, io, json, mimetypes, os, sys, tempfile, threading, time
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
    return s == 412 or "conditionNotMet" in repr(e) or "412" in str(e)[:200]


def retry(fn, tries=5, base=1.0, sleep=time.sleep):
    for i in range(tries):
        try:
            return fn()
        except Exception as e:
            s = _status(e)
            if i == tries - 1 or not (s == 429 or (s is not None and 500 <= s < 600)):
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


def walk(svc, root_id):
    """Yield dicts: rel, drive_id, name, mime, size, md5, mtime, and optional skip reason."""
    seen = set([root_id])
    stack = [(root_id, "")]
    while stack:
        fid, prefix = stack.pop()
        for f in _list(svc, fid):
            name = f.get("name", "")
            if housekeeping(name): continue
            rel = prefix + name
            if f.get("mimeType") == SHORTCUT:
                tid = (f.get("shortcutDetails") or {}).get("targetId")
                if not tid: continue
                try:
                    f = retry(lambda: svc.files().get(fileId=tid, supportsAllDrives=True,
                              fields="id,name,mimeType,size,md5Checksum,modifiedTime,parents").execute())
                except Exception:
                    continue
            if f.get("mimeType") == FOLDER:
                if f["id"] in seen: continue
                seen.add(f["id"])
                stack.append((f["id"], rel + "/"))
                continue
            e = {"rel": rel, "drive_id": f["id"], "name": name, "mime": f.get("mimeType"),
                 "size": int(f.get("size") or 0), "md5": f.get("md5Checksum"), "mtime": f.get("modifiedTime")}
            if (f.get("mimeType") or "").startswith(GOOGLE_NATIVE_PREFIX): e["skip"] = "google_native"
            elif e["size"] > MAX_BYTES: e["skip"] = "too_large"
            yield e


# ---------- manifest ----------
class Manifest:
    def __init__(self, path):
        self.path = path; self.done = set(); self.lock = threading.Lock()
        if os.path.exists(path):
            for line in open(path):
                try:
                    r = json.loads(line)
                    if r.get("status") in ("uploaded", "exists", "skipped"):
                        self.done.add((r.get("drive_id"), r.get("md5")))
                except Exception:
                    pass

    def is_done(self, e):
        return (e["drive_id"], e["md5"]) in self.done

    def record(self, r):
        with self.lock:
            with open(self.path, "a") as f: f.write(json.dumps(r) + "\n")
            if r.get("status") in ("uploaded", "exists", "skipped"):
                self.done.add((r.get("drive_id"), r.get("md5")))


# ---------- copy ----------
def download_to(svc, drive_id, dest):
    from googleapiclient.http import MediaIoBaseDownload
    with open(dest, "wb") as fh:
        dl = MediaIoBaseDownload(fh, svc.files().get_media(fileId=drive_id, supportsAllDrives=True), chunksize=16 << 20)
        done = False
        while not done:
            _, done = retry(dl.next_chunk)


def process(e, svc, bucket, tmpdir, download=download_to):
    base = {"rel": e["rel"], "drive_id": e["drive_id"], "md5": e["md5"], "size": e["size"], "mtime": e["mtime"]}
    if e.get("skip"):
        return dict(base, status="skipped", reason=e["skip"])
    ext = os.path.splitext(e["name"])[1].lower()
    fd, tmp = tempfile.mkstemp(dir=tmpdir, prefix="dl_"); os.close(fd)
    sha = None
    try:
        download(svc, e["drive_id"], tmp)
        h = hashlib.sha256(); head = b""
        with open(tmp, "rb") as f:
            for chunk in iter(lambda: f.read(8 << 20), b""):
                if not head: head = chunk[:256]
                h.update(chunk)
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
        return dict(base, status="error", error=repr(ex)[:300])
    finally:
        try: os.unlink(tmp)
        except OSError: pass


# ---------- receipts ----------
def receipt_result(r):
    return {"uploaded": "received", "exists": "already held", "skipped": "not accepted"}.get(r["status"], "failed, will retry")


def receipt_rows(results):
    now = datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    return [[now, r["rel"], "%.2f" % (r["size"] / 1048576.0), r.get("kind") or "n/a", receipt_result(r)] for r in results]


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
def sweep_root(name, root_id, cfg, service_factory, bucket, dry_run=False, home=None, download=download_to, log=print):
    home = home or HOME
    tmpdir = os.path.join(home, "tmp"); os.makedirs(tmpdir, exist_ok=True)
    man = Manifest(os.path.join(home, "%s.jsonl" % name))
    local = threading.local()
    def svc():
        if not hasattr(local, "s"): local.s = service_factory()
        return local.s
    todo = [e for e in walk(svc(), root_id) if not man.is_done(e)]
    log("%s: %d new/changed files" % (name, len(todo)))
    if dry_run:
        for e in todo: log("  would copy %s (%d bytes)%s" % (e["rel"], e["size"], " [skip: %s]" % e["skip"] if e.get("skip") else ""))
        return []
    def work(e):
        r = process(e, svc(), bucket, tmpdir, download); man.record(r); return r
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(work, todo))
    stats = {}
    for r in results: stats[r["status"]] = stats.get(r["status"], 0) + 1
    log("%s: %s" % (name, stats))
    if os.path.exists(man.path):
        retry(lambda: bucket.blob("manifest/sweep_%s.jsonl" % name).upload_from_filename(man.path, content_type="application/x-ndjson"))
    if name == cfg.get("receipts_root") and results:
        append_receipts(svc(), root_id, receipt_rows(results))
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
        for n, rid in roots.items():
            print(time.strftime("%H:%M:%S"), "sweeping", n, flush=True)
            sweep_root(n, rid, cfg, service_factory, bucket, dry_run=a.dry_run)
        return 0
    except SweepError as e:
        print("ERROR:", e, file=sys.stderr); return 2
    finally:
        lockf.close()


if __name__ == "__main__":
    sys.exit(main())
