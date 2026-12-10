"""Start the real server with the in-memory GCS fake and drive a 3-file batch (one duplicate) over HTTP, then run intake (stubbed models).
  .venv/bin/python -m tests.sim_local"""
import json, subprocess, sys, time, urllib.request, urllib.parse, hashlib
from tests.conftest import make_pdf

URL = "http://127.0.0.1:8099"
HD = {"X-Dev-Email": "dev@example.test", "Content-Type": "application/json"}


def call(path, body=None, method=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(URL + path, data=data, headers=HD, method=method or ("POST" if data is not None else "GET"))
    return json.load(urllib.request.urlopen(req))


def main():
    srv = subprocess.Popen([sys.executable, "-m", "upload.local_dev"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try: call("/healthz"); break
            except Exception: time.sleep(0.2)
        bid = call("/api/batches", {})["batch_id"]
        a = make_pdf(3, "a"); files = [a, make_pdf(2, "b"), a]       # third is the same bytes as the first
        for d in files:
            sha = hashlib.sha256(d).hexdigest()
            r = call(f"/api/batches/{bid}/files", {"sha256": sha, "name": "f.pdf", "bytes": len(d), "content_type": "application/pdf"})
            print("file", sha[:8], "duplicate" if r["duplicate"] else "new")
            if not r["duplicate"]:
                call("/__fake_put?uri=" + urllib.parse.quote(r["session_uri"]), raw=d, method="PUT")
                call(f"/api/batches/{bid}/files/{sha}/done", {})
        print("closed:", call(f"/api/batches/{bid}/close", {}))
        print("intake:", call(f"/__run_intake/{bid}", {}))
        docs = call(f"/api/review/batches/{bid}/documents")
        print("documents:", len(docs["documents"]), "flags:", [d["flags"] for d in docs["documents"]])
        assert len(docs["documents"]) == 2
        print("OK")
    finally:
        srv.terminate()


if __name__ == "__main__":
    main()
