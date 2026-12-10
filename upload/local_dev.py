"""Run the service locally with the in-memory GCS fake and a STUBBED Google (no network). NOT for deployment.
  python -m upload.local_dev  ->  http://127.0.0.1:8099
Sign-in: /auth/google/start redirects to a local stub; fake codes look like  stub:<email>[:<hd>]  (see tests/sim_local.py).
The X-Dev-Email header path (DEV_TRUST_IAP_EMAIL) also stays on here for quick curl checks."""
import uvicorn
from common.store import MemoryStore
from .app import create_app
from .fake_google import FakeGoogle

store = MemoryStore()
store.put_json("config/allowlist.json", {"users": [{"email": "dev@example.test", "role": "admin", "site": "EHRC"},
                                                   {"email": "vendor@example.test", "role": "admin", "site": "EHRC", "external": True}]})
fg = FakeGoogle()


def _exchange(code):
    _, email, *hd = code.split(":")
    return fg.token(email, hd=hd[0] if hd else None)


oauth = fg.oauth(jwt_secret="local-dev-jwt-secret-not-for-production-0123456789", client_secret="local-dev-secret")
oauth._exchange = _exchange
oauth.redirect_uri = "http://127.0.0.1:8099/auth/google/callback"
app = create_app(store=store, oauth=oauth, trigger=lambda b: False, dev_trust=True, service_origins=["http://127.0.0.1:8099"])

# Dev-only helpers standing in for the browser's PUT to GCS and for the Cloud Run job (stubbed model calls).
from fastapi import Request
import json as _json


@app.put("/__fake_put")
async def fake_put(request: Request, uri: str):
    store.fake_put(uri, await request.body())
    return {"ok": True}


@app.post("/__run_intake/{bid}")
def run_intake(bid: str):
    from intake.pipeline import run_batch

    class Stub:
        def extract(self, j): return _json.dumps({"uhid": "UHID-000000", "printed_title": "", "is_blank": False})
        def classify(self, j): return _json.dumps({"form_code": "FACESHEET"})
    return run_batch(store, bid, Stub(), workers=2)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8099)
