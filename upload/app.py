"""mrd-upload: FastAPI service. Logs carry batch ids, sha256 ids and counts only."""
import os, logging
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse, FileResponse, Response, HTMLResponse
from mrdcommon.store import GcsStore, MemoryStore
from . import batches as B
from . import auth as A
from .auth import Auth, Allowlist, GoogleOAuth
from .jobtrigger import trigger_intake
from . import review as RV

log = logging.getLogger("mrd.upload")
HERE = os.path.dirname(os.path.abspath(__file__))
# GIS needs exactly its script, style, frame and connect paths under accounts.google.com/gsi/; the page PUTs files straight to GCS.
CSP = ("default-src 'self'; script-src 'self' https://accounts.google.com/gsi/client; "
       "style-src 'self' 'unsafe-inline' https://accounts.google.com/gsi/style; frame-src https://accounts.google.com/gsi/; "
       "connect-src 'self' https://accounts.google.com/gsi/ https://storage.googleapis.com; img-src 'self' data: blob: https://storage.googleapis.com; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'")


def create_app(store=None, oauth=None, trigger=None, dev_trust=None, service_origins=None, mirror=None):
    store = store or GcsStore(os.environ.get("INBOX_BUCKET", "clinical-infra-mrd-inbox"))
    oauth = oauth or GoogleOAuth.from_env()
    dev = dev_trust if dev_trust is not None else os.environ.get("DEV_TRUST_IAP_EMAIL") == "1"
    if getattr(oauth, "store", None) is None:
        oauth.store = store
    auth = Auth(Allowlist(store), oauth, dev)
    trigger = trigger or trigger_intake
    app = FastAPI(title="mrd-upload", docs_url=None, redoc_url=None)
    app.state.store, app.state.auth = store, auth

    @app.middleware("http")
    async def csrf(request, call_next):
        # SameSite=Lax already stops cross-site POSTs; the custom header is the second lock (a cross-origin form cannot set it).
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-requested-with") != "mrd":
            return JSONResponse({"error": "Missing X-Requested-With header."}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request, call_next):
        r = await call_next(request)
        r.headers.setdefault("Content-Security-Policy", CSP)
        r.headers.setdefault("X-Content-Type-Options", "nosniff")
        return r

    @app.exception_handler(B.Reject)
    async def _rej(_, e):
        return JSONResponse({"error": e.msg, **({"busy": True} if e.busy else {})}, status_code=e.status)

    def me(request):
        return auth.user(request)

    origins = [o.strip().rstrip("/") for o in (service_origins if service_origins is not None else os.environ.get("SERVICE_ORIGINS", "").split(",")) if o.strip()]
    if dev:
        origins += [o for o in ("http://localhost:8080", "http://127.0.0.1:8080") if o not in origins]   # gcloud run services proxy, dev only

    def origin(request):
        """Origin for the GCS session (CORS). Only an allowlisted value is ever used; unset config fails closed."""
        if not origins:
            raise B.Reject(503, "The upload service is not fully set up yet (allowed origins missing). Please tell the records team.")
        o = (request.headers.get("origin") or "").rstrip("/")
        return o if o in origins else origins[0]

    def mine_batch(request, bid, write=False):
        u = me(request)
        m = B.get_batch(store, bid)
        if write:      # reviewers are read-only; only the batch owner or an admin may change a batch
            if not (m["operator"] == u["email"] and u["role"] in ("scanner", "admin")) and u["role"] != "admin":
                raise HTTPException(403, "Only the operator who started this batch can change it.")
        elif not B.can_see(u, m):
            raise HTTPException(403, "This batch belongs to another operator.")
        return u, m

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")

    @app.get("/")
    def index():
        return FileResponse(os.path.join(HERE, "static", "index.html"))

    NOCACHE = {"Cache-Control": "no-store"}

    @app.get("/auth/status")
    def auth_status():
        return {"configured": oauth.configured()}

    @app.get("/auth/config")
    def auth_config():
        """Public client id + a fresh per-page nonce (also set as a signed, HttpOnly, SameSite=Strict cookie the ID token must match)."""
        if not oauth.configured():
            return JSONResponse({"configured": False}, headers=NOCACHE)
        nonce, cookie = oauth.new_nonce()
        r = JSONResponse({"configured": True, "client_id": oauth.client_id, "nonce": nonce}, headers=NOCACHE)
        r.set_cookie(A.NONCE_COOKIE, cookie, max_age=A.NONCE_TTL, path=A.NONCE_PATH, httponly=True, secure=True, samesite="strict")
        return r

    def refuse(reason, status=403):
        log.warning("sign-in refused reason=%s", reason)
        r = JSONResponse({"error": A.REFUSALS.get(reason, A.REFUSALS["verify"])}, status_code=status, headers=NOCACHE)
        r.delete_cookie(A.NONCE_COOKIE, path=A.NONCE_PATH, secure=True, httponly=True, samesite="strict")     # a nonce is single-use
        return r

    @app.post("/auth/google/idtoken")
    async def google_idtoken(request: Request):
        # X-Requested-With: mrd is enforced by the csrf middleware (403 before we get here).
        if not oauth.configured():
            return refuse("config", 503)
        if (request.headers.get("origin") or "").rstrip("/") not in origins:
            return refuse("origin")
        try:
            body = await request.json()
            cred = body.get("credential") if isinstance(body, dict) else None
            if not isinstance(cred, str) or not cred:
                raise ValueError("credential")
            g = await run_in_threadpool(oauth.identity, cred, request.cookies.get(A.NONCE_COOKIE, ""))     # JWKS fetch blocks: keep it off the event loop
        except Exception as e:
            log.warning("id token rejected: %s", str(e) if isinstance(e, ValueError) else type(e).__name__)
            return refuse("verify")
        why = A.decide(g["email"], g["email_verified"], g["hd"], await run_in_threadpool(auth.allowlist.lookup, g["email"]))   # may read GCS
        if why:
            return refuse(why)
        r = JSONResponse({"ok": True}, headers=NOCACHE)
        r.delete_cookie(A.NONCE_COOKIE, path=A.NONCE_PATH, secure=True, httponly=True, samesite="strict")
        r.set_cookie(A.SESSION_COOKIE, oauth.sign_session(g["email"], g["hd"]), max_age=A.SESSION_TTL, path="/", httponly=True, secure=True, samesite="lax")
        log.info("sign-in ok")
        return r

    @app.post("/auth/logout")
    def logout(request: Request):
        c = oauth.read_session(request.cookies.get(A.SESSION_COOKIE, ""))
        err = None
        if c and c.get("jti"):
            try:
                auth.revocations.revoke(c["jti"], c.get("exp"))      # the copied cookie dies too, not just this browser's copy
            except Exception:
                log.exception("session revocation write failed")
                err = "Signed out here, but the server could not record it. Please tell the records team."
        r = JSONResponse({"ok": err is None, **({"error": err} if err else {})}, status_code=200 if err is None else 500, headers=NOCACHE)
        r.delete_cookie(A.SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")      # always clear this browser's cookie
        return r

    @app.get("/api/me")
    def api_me(request: Request):
        return me(request)

    @app.post("/api/batches")
    async def api_create(request: Request):
        u = me(request)
        if u["role"] not in ("scanner", "admin"):
            raise HTTPException(403, "Your account can view batches but not create them.")
        body = await request.json() if await request.body() else {}
        m = B.create_batch(store, u, body.get("site"), body.get("note"))
        log.info("batch opened batch=%s", m["batch_id"])
        return B.summarise(m)

    @app.get("/api/batches")
    def api_list(request: Request, mine: int = 1):
        return {"batches": B.list_batches(store, me(request), mine=bool(mine))}

    @app.get("/api/batches/{bid}")
    def api_get(request: Request, bid: str):
        _, m = mine_batch(request, bid)
        return {**B.summarise(m), "files": [{**{k: f.get(k) for k in ("sha256", "original_name", "bytes", "status")},
                                                          **({"note": B.BUSY_MSG} if B._pending(f) and m["closed_at"] else {})} for f in m["files"]]}

    @app.post("/api/batches/{bid}/files")
    async def api_file(request: Request, bid: str):
        mine_batch(request, bid, write=True)
        r = B.register_file(store, bid, await request.json(), origin(request))
        log.info("file registered batch=%s duplicate=%s", bid, r["duplicate"])
        return r

    @app.post("/api/files/known")
    async def api_known(request: Request):
        u = me(request)
        if u["role"] not in ("scanner", "admin"):
            raise HTTPException(403, "Your account can view batches but not upload.")
        body = await request.json()
        return {"known": await run_in_threadpool(B.known_shas, store, body.get("sha256") if isinstance(body, dict) else None)}

    @app.post("/api/batches/{bid}/files/{sha}/done")
    def api_done(request: Request, bid: str, sha: str):
        mine_batch(request, bid, write=True)
        r = B.file_done(store, bid, sha)
        log.info("file done batch=%s sha=%s status=%s", bid, sha[:12], r["status"])
        if r.pop("late", False):                      # file_done queued it (work/queue); the batch was closed earlier, so no close will start intake
            try:
                log.info("late file intake batch=%s job_started=%s", bid, bool(trigger(bid, sha)))
            except Exception:
                log.exception("job trigger error batch=%s", bid)
        return r

    @app.post("/api/batches/{bid}/close")
    def api_close(request: Request, bid: str):
        mine_batch(request, bid, write=True)
        m, newly = B.close_batch(store, bid)
        started = False
        if newly and any(f["status"] in ("received", "queued") for f in m["files"]):
            try:
                started = bool(trigger(bid))
            except Exception:
                log.exception("job trigger error batch=%s", bid)
        log.info("batch closed batch=%s job_started=%s", bid, started)
        return {**B.summarise(m), "job_started": started}

    @app.get("/api/review/batches/{bid}/documents")
    def api_review(request: Request, bid: str):
        u = me(request)
        if u["role"] not in ("reviewer", "admin"):
            raise HTTPException(403, "Only reviewers can see results.")
        B.get_batch(store, bid)
        docs = []
        for k in store.list(f"filed/records/{bid}/"):
            r = store.get_json(k)
            docs.append({"doc_id": r["doc_id"], "pages": r["pages"], "lexicon_class": r["lexicon_class"], "form_code": r["form_code"],
                         "uhid_found": bool(r.get("uhid")), "admission_found": bool(r.get("ip_number")), "admission_matched": r.get("admission_matched", False),
                         "flags": r["flags"], "decided_by": r["decided_by"]})
        return {"batch_id": bid, "summary": store.get_json(f"filed/summaries/{bid}.json"), "documents": docs}

    mirror = mirror or store.other(os.environ.get("MIRROR_BUCKET", "clinical-infra-mrd-drive-mirror"))
    RV.register(app, me, mirror)
    return app


def app_factory():
    return create_app()
