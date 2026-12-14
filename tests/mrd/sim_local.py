"""Start the real server with the in-memory GCS fake and drive a 3-file batch (one duplicate) over HTTP, then run intake (stubbed models).
  .venv/bin/python -m tests.mrd.sim_local"""
import json, subprocess, sys, time, urllib.request, urllib.parse, urllib.error, hashlib
from tests.mrd.conftest import make_pdf

URL = "http://127.0.0.1:8099"
COOKIES = {}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None


OPEN = urllib.request.build_opener(NoRedirect).open


def call(path, body=None, method=None, raw=None, full=False, headers=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    hd = {"Content-Type": "application/json", "X-Requested-With": "mrd", "Cookie": "; ".join(f"{k}={v}" for k, v in COOKIES.items()), **(headers or {})}
    req = urllib.request.Request(URL + path, data=data, headers=hd, method=method or ("POST" if data is not None else "GET"))
    try:
        r = OPEN(req)
    except urllib.error.HTTPError as e:
        r = e
    for c in r.headers.get_all("Set-Cookie") or []:       # the Secure flag is ignored here: this client speaks plain http to localhost
        k, v = c.split(";")[0].split("=", 1)
        COOKIES.pop(k, None) if "Max-Age=0" in c else COOKIES.__setitem__(k, v)
    return r if full else json.load(r)


def sign_in(email, hd=None):
    """The real flow against the stubbed Google: /auth/config (nonce) -> locally signed ID token -> POST /auth/google/idtoken -> session cookie."""
    cfg = call("/auth/config")
    assert cfg["configured"] and cfg["nonce"] and "mrd_nonce" in COOKIES
    tok = call("/__fake_token", {"email": email, "hd": hd, "nonce": cfg["nonce"]})
    assert call("/auth/google/idtoken", tok, headers={"Origin": URL}, full=True).status == 200 and "mrd_session" in COOKIES, "sign-in failed"
    assert call("/api/me")["email"] == email


def main():
    srv = subprocess.Popen([sys.executable, "-m", "upload.local_dev"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try: call("/healthz"); break
            except Exception: time.sleep(0.2)
        assert call("/api/me", full=True).status == 401          # nothing works before sign-in
        sign_in("vendor@example.test")                           # allowlisted external vendor account
        call("/auth/logout", {}); assert "mrd_session" not in COOKIES and call("/api/me", full=True).status == 401
        sign_in("vendor@example.test")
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
