"""Hourly Drive -> bucket sweeper (interim upload path until the upload tool goes public).

Copies every new file under each watched Drive folder into gs://clinical-infra-mrd-drive-mirror
(objects/<sha256>, deduplicated), then appends a receipt row per file to _RECEIPTS.csv in the
MRD Scan Inbox so the scanning team can see what arrived. Read-only against Drive except that
one receipts file. Each root has its own manifest; a lock directory prevents overlapping runs."""
import csv, json, os, subprocess, sys, time
DRIVE = os.path.expanduser("~/Library/CloudStorage/GoogleDrive-vinay.bhardwaj@even.in")
INBOX = os.path.join(DRIVE, "My Drive", "MRD Scan Inbox")
ROOTS = {  # name -> (path, local manifest, bucket manifest)
    "inbox": (INBOX, "~/mrd/sweep/inbox.jsonl", "manifest/inbox.jsonl"),
    "rcr": (os.path.join(DRIVE, ".shortcut-targets-by-id/1FypZDVIuOIWA5Li5lD4Nk5qu_JHik2Cj"), "~/mrd/rcr/manifest.jsonl", "manifest/rcr_2026-12-10.jsonl"),
    "shwetha": (os.path.join(DRIVE, ".shortcut-targets-by-id/12kOF3jCG33T9l9fPnU8hK0U7f11J60PB"), "~/mrd/manifest.jsonl", "manifest/manifest.jsonl"),
}
MIRROR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mirror.py")
PY = sys.executable
RECEIPTS = os.path.join(INBOX, "_RECEIPTS.csv")

def rows(path):
    p = os.path.expanduser(path)
    if not os.path.exists(p): return []
    out = []
    for l in open(p):
        try: out.append(json.loads(l))
        except Exception: pass
    return out

def main():
    os.makedirs(os.path.expanduser("~/mrd/sweep"), exist_ok=True)
    for name, (root, man, obj) in ROOTS.items():
        lock = os.path.expanduser(f"~/mrd/sweep/{name}.lock")
        try: os.mkdir(lock)
        except FileExistsError:
            if time.time() - os.path.getmtime(lock) < 6 * 3600:
                print(name, "busy, skipped", flush=True); continue
        if not os.path.isdir(root):
            print(name, "root not visible", flush=True); os.rmdir(lock); continue
        before = len(rows(man))
        env = {**os.environ, "MRD_ROOT": root, "MRD_MANIFEST": os.path.expanduser(man), "MRD_MANIFEST_OBJ": obj}
        r = subprocess.run([PY, MIRROR], env=env, capture_output=True, text=True)
        print(name, (r.stdout.strip().splitlines() or ["(no output)"])[-1], flush=True)
        new = rows(man)[before:]
        if name == "inbox" and new:
            first = not os.path.exists(RECEIPTS)
            with open(RECEIPTS, "a", newline="") as f:
                w = csv.writer(f)
                if first: w.writerow(["received_ist", "file", "size_mb", "real_type", "result"])
                for x in new:
                    res = {"uploaded": "received", "exists": "already held", "skipped": "not accepted", "error": "failed, will retry"}.get(x.get("status"), x.get("status"))
                    w.writerow([time.strftime("%Y-%m-%d %H:%M"), x.get("rel"), round(x.get("size", 0) / 1e6, 2), x.get("kind", ""), res])
        os.rmdir(lock)

if __name__ == "__main__": main()
