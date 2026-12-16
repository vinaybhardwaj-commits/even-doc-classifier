"""Local run of the drive-upload engine: real upload.local_dev server (in-memory GCS), the real drive.js engine under node, a synthetic tree
(1,200 small scans + junk). Prints the numbers.   python3 -m tests.mrd.sim_drive"""
import json, os, subprocess, sys, tempfile, time, hashlib
from tests.mrd import sim_local as S


def make_tree(root, n, seed, junk=True):
    top = os.path.join(root, "SCANDRIVE" + seed)
    def w(rel, data):
        p = os.path.join(top, rel); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(data)
    magic = {"pdf": b"%PDF-1.4\n", "jpg": b"\xff\xd8\xff\xe0", "png": b"\x89PNG\r\n\x1a\n", "tif": b"II*\x00"}
    exts = list(magic)
    for i in range(n):
        e = exts[i % 4] if i % 7 == 0 else "pdf"
        name = ("scan%04d.%s" % (i, e)) if i % 3 else ("SCAN%04d.%s" % (i, e.upper()))
        w(f"box{i // 100:02d}/day{i % 5}/{name}", magic[e] + f"synthetic {seed} {i}".encode() + os.urandom(64))
    nj = 0
    if junk:
        for rel, data in [(".DS_Store", b"x"), ("box00/._scan0000.pdf", b"%PDF-"), ("box00/Thumbs.db", b"x"), ("box01/desktop.ini", b"x"), ("$RECYCLE.BIN/S-1/del.pdf", b"%PDF-1"),
                          ("System Volume Information/x.pdf", b"%PDF-1"), (".Trashes/501/t.pdf", b"%PDF-1"), (".Spotlight-V100/s.pdf", b"%PDF-1"), (".fseventsd/f.pdf", b"%PDF-1"),
                          ("box02/zero.pdf", b""), ("box02/.hidden.pdf", b"%PDF-1 hidden"), ("box03/notes.txt", b"hi"), ("box03/movie.mp4", b"v")]:
            w(rel, data); nj += 1
    return top, nj


def node(*a):
    r = subprocess.run(["node", "tests/js/sim_drive.js", *a], capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def main():
    srv = subprocess.Popen([sys.executable, "-m", "upload.local_dev"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tmp = tempfile.mkdtemp()
    try:
        for _ in range(50):
            try: S.call("/healthz"); break
            except Exception: time.sleep(0.2)
        S.sign_in("vendor@example.test"); cookie = "; ".join(f"{k}={v}" for k, v in S.COOKIES.items())
        top, nj = make_tree(tmp, 1200, "A")
        st = os.path.join(tmp, "stateA.json")
        r1 = node(S.URL, cookie, top, "0", "0", st); print("run 1 (pick drive, Upload all):", r1)
        r2 = node(S.URL, cookie, top, "0", "0", st); print("run 2 (re-pick, same browser):", r2)
        r3 = node(S.URL, cookie, top, "0", "1", st + ".fresh"); print("run 3 (re-pick, fresh browser):", r3)
        batches = S.call("/api/batches?mine=1")["batches"]
        files = []
        for b in batches: files += S.call("/api/batches/" + b["batch_id"])["files"]
        names = [f["original_name"] for f in files]
        junk = [n for n in names if n.lower() in (".ds_store", "thumbs.db", "desktop.ini", "zero.pdf", ".hidden.pdf", "notes.txt", "movie.mp4", "del.pdf", "t.pdf", "s.pdf", "f.pdf") or n.startswith("._")]
        print(f"server: {len(batches)} batches, closed={sum(1 for b in batches if b['closed_at'])}, files={len(files)}, junk uploaded={len(junk)}, junk files in tree={nj}")
        assert r1["uploaded"] == 1200 and r1["failed"] == 0 and r1["closed"] == 3 and r1["batches"] == 3 and len(junk) == 0
        assert r2["total"] == 0 and r2["resumed"] == 1200 and r2["puts"] == 0 and r3["uploaded"] == 0 and r3["already"] == 1200 and r3["puts"] == 0
        assert len(batches) == 3 and all(b["closed_at"] for b in batches) and len(files) == 1200
        # interrupted run: first 120 of 300, then re-pick the whole drive
        top2, _ = make_tree(tmp, 300, "B", junk=False); st2 = os.path.join(tmp, "stateB.json")
        a = node(S.URL, cookie, top2, "120", "0", st2); b = node(S.URL, cookie, top2, "0", "0", st2)
        print("interrupted run (120 of 300):", a["uploaded"], "| re-pick:", {k: b[k] for k in ("resumed", "total", "uploaded", "puts")})
        assert a["uploaded"] == 120 and b["resumed"] == 120 and b["uploaded"] == 180
        print("OK")
    finally:
        srv.terminate()


if __name__ == "__main__":
    main()
