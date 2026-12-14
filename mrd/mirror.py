"""Mirror the MRD scanned-records Drive folder into gs://clinical-infra-mrd-drive-mirror.
Objects are named by SHA-256 (no PHI in names); the manifest maps Drive path -> sha256.
Resumable: files already in the manifest are skipped. Read-only against Drive."""
import os, sys, json, hashlib, time, threading, mimetypes
from concurrent.futures import ThreadPoolExecutor, as_completed
from google.cloud import storage

ROOT = os.path.expanduser(os.environ.get("MRD_ROOT", "~/Library/CloudStorage/GoogleDrive-vinay.bhardwaj@even.in/.shortcut-targets-by-id/12kOF3jCG33T9l9fPnU8hK0U7f11J60PB"))
BUCKET = "clinical-infra-mrd-drive-mirror"
MAN = os.path.expanduser(os.environ.get("MRD_MANIFEST", "~/mrd/manifest.jsonl"))
MAN_OBJ = os.environ.get("MRD_MANIFEST_OBJ", "manifest/manifest.jsonl")
SKIP_EXT = {".exe", ".lnk"}
MAX_BYTES = 1_000_000_000  # skip the 3.07 GB archive zip (plan R-12)

client = storage.Client(project="clinical-infra")
bucket = client.bucket(BUCKET)
lock = threading.Lock()

done = set()
if os.path.exists(MAN):
    for line in open(MAN):
        try:
            r = json.loads(line)
            if r.get("status") in ("uploaded", "exists", "skipped"): done.add(r["rel"])
        except Exception: pass

MAGIC = [(b"%PDF", "pdf"), (b"\xff\xd8\xff", "jpeg"), (b"\x89PNG", "png"), (b"II*\x00", "tiff"), (b"MM\x00*", "tiff"),
         (b"PK\x03\x04", "zip_or_office"), (b"GIF8", "gif"), (b"BM", "bmp"), (b"\xd0\xcf\x11\xe0", "ole_office"), (b"Rar!", "rar"), (b"7z\xbc\xaf", "7z")]
def sniff(head):
    if len(head) >= 132 and head[128:132] == b"DICM": return "dicom"
    if head[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1"): return "heic"
    if head[4:8] == b"ftyp": return "mp4_like"
    for m, k in MAGIC:
        if head.startswith(m): return k
    return "unknown" if head else "empty"

def record(r):
    with lock:
        with open(MAN, "a") as f: f.write(json.dumps(r) + "\n")

def one(path, rel):
    st = os.stat(path)
    ext = os.path.splitext(path)[1].lower()
    base = {"rel": rel, "size": st.st_size, "mtime": int(st.st_mtime)}
    bn = os.path.basename(path)
    if bn.startswith(("_RECEIPTS", "README - ", ".")):
        return {**base, "status": "skipped", "reason": "inbox_housekeeping"}
    if ext in SKIP_EXT or st.st_size > MAX_BYTES:
        return {**base, "status": "skipped", "reason": "ext" if ext in SKIP_EXT else "too_large"}
    for attempt in range(4):
        try:
            h = hashlib.sha256(); head = b""
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(8 << 20), b""):
                    if not head: head = chunk[:256]
                    h.update(chunk)
            kind = sniff(head); base["kind"] = kind
            sha = h.hexdigest()
            blob = bucket.blob(f"objects/{sha}{ext}")
            if blob.exists():
                return {**base, "sha256": sha, "object": blob.name, "status": "exists"}
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            blob.upload_from_filename(path, content_type=ctype, if_generation_match=0, timeout=600)
            return {**base, "sha256": sha, "object": blob.name, "status": "uploaded"}
        except Exception as e:
            err = repr(e)[:300]
            if "conditionNotMet" in err or "412" in err:
                return {**base, "sha256": sha, "object": f"objects/{sha}{ext}", "status": "exists"}
            time.sleep(5 * (attempt + 1))
    return {**base, "status": "error", "error": err}

def main():
    import queue
    stats = {}; n = [0]; t0 = time.time()
    up = ThreadPoolExecutor(6); futs = []
    def submit(p, rel):
        futs.append(up.submit(one, p, rel))
    # parallel directory walk: Drive for desktop lists folders lazily over the network
    q = queue.Queue(); q.put(ROOT); seen = [0]
    def walker():
        while True:
            d = q.get()
            if d is None: q.task_done(); return
            try:
                for e in os.scandir(d):
                    if e.is_dir(follow_symlinks=False): q.put(e.path)
                    else:
                        rel = os.path.relpath(e.path, ROOT)
                        if rel not in done:
                            with lock: submit(e.path, rel)
            except Exception as ex:
                record({"rel": os.path.relpath(d, ROOT), "status": "error", "error": "listdir " + repr(ex)[:200]})
            with lock:
                seen[0] += 1
                if seen[0] % 100 == 0: print(f"{time.strftime('%H:%M:%S')} folders listed {seen[0]}, files queued {len(futs)}", flush=True)
            q.task_done()
    ws = [threading.Thread(target=walker, daemon=True) for _ in range(16)]
    for w in ws: w.start()
    q.join()
    for _ in ws: q.put(None)
    print(f"{time.strftime('%H:%M:%S')} walk done: {seen[0]} folders, {len(futs)} files to do (already done {len(done)})", flush=True)
    for fu in as_completed(list(futs)):
        r = fu.result(); record(r); n[0] += 1
        stats[r["status"]] = stats.get(r["status"], 0) + 1
        if n[0] % 200 == 0 or n[0] == len(futs):
            print(f"{time.strftime('%H:%M:%S')} {n[0]}/{len(futs)} {stats} {int(time.time()-t0)}s", flush=True)
    up.shutdown()
    bucket.blob(MAN_OBJ).upload_from_filename(MAN, content_type="application/x-ndjson")
    print("DONE", stats, flush=True)

if __name__ == "__main__": main()
