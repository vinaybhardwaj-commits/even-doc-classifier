"""Run the service locally with the in-memory GCS fake and dev-trusted email header. NOT for deployment.
  python -m upload.local_dev  ->  http://127.0.0.1:8099  (send header X-Dev-Email: dev@example.test)"""
import uvicorn
from common.store import MemoryStore
from .app import create_app

store = MemoryStore()
store.put_json("config/allowlist.json", {"users": [{"email": "dev@example.test", "role": "admin", "site": "EHRC"}]})
app = create_app(store=store, verifier=lambda t: t, trigger=lambda b: False, dev_trust=True, client_id="local", service_origins=["http://127.0.0.1:8099"])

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
