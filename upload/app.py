"""mrd-upload: FastAPI service. Logs carry batch ids, sha256 ids and counts only."""
import os, logging
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse, FileResponse, Response
from common.store import GcsStore, MemoryStore
from . import batches as B
from .auth import Auth, Allowlist, google_verifier
from .jobtrigger import trigger_intake

log = logging.getLogger("mrd.upload")
HERE = os.path.dirname(os.path.abspath(__file__))


def create_app(store=None, verifier=None, trigger=None, dev_trust=None, client_id=None, service_origins=None):
    store = store or GcsStore(os.environ.get("INBOX_BUCKET", "clinical-infra-mrd-inbox"))
    client_id = client_id if client_id is not None else os.environ.get("GOOGLE_CLIENT_ID", "")
    verifier = verifier or google_verifier(client_id)
    dev = dev_trust if dev_trust is not None else os.environ.get("DEV_TRUST_IAP_EMAIL") == "1"
    auth = Auth(Allowlist(store), verifier, dev)
    trigger = trigger or trigger_intake
    app = FastAPI(title="mrd-upload", docs_url=None, redoc_url=None)
    app.state.store, app.state.auth = store, auth

    @app.exception_handler(B.Reject)
    async def _rej(_, e):
        return JSONResponse({"error": e.msg}, status_code=e.status)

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

    @app.get("/")
    def index():
        return FileResponse(os.path.join(HERE, "static", "index.html"))

    @app.get("/config.js")
    def config_js():
        return Response(f"window.GOOGLE_CLIENT_ID={client_id!r};", media_type="application/javascript")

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
        return {**B.summarise(m), "files": [{k: f.get(k) for k in ("sha256", "original_name", "bytes", "status")} for f in m["files"]]}

    @app.post("/api/batches/{bid}/files")
    async def api_file(request: Request, bid: str):
        mine_batch(request, bid, write=True)
        r = B.register_file(store, bid, await request.json(), origin(request))
        log.info("file registered batch=%s duplicate=%s", bid, r["duplicate"])
        return r

    @app.post("/api/batches/{bid}/files/{sha}/done")
    def api_done(request: Request, bid: str, sha: str):
        mine_batch(request, bid, write=True)
        r = B.file_done(store, bid, sha)
        log.info("file done batch=%s sha=%s status=%s", bid, sha[:12], r["status"])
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

    return app


def app_factory():
    return create_app()
