import hashlib, json, pytest
import pymupdf as fitz
from fastapi.testclient import TestClient
from common.store import MemoryStore
from upload.app import create_app

H = lambda b: hashlib.sha256(b).hexdigest()


def make_pdf(n=3, tag="x"):
    d = fitz.open()
    for i in range(n):
        d.new_page(width=595, height=842).insert_text((72, 100), f"synthetic page {i+1} {tag}", fontsize=20)
    return d.tobytes()


def allow(store, users):
    store.put_json("config/allowlist.json", {"users": users})


@pytest.fixture
def store():
    s = MemoryStore()
    allow(s, [{"email": "scan@example.test", "role": "scanner", "site": "EHRC"},
              {"email": "rev@example.test", "role": "reviewer", "site": "EHRC"},
              {"email": "other@example.test", "role": "scanner", "site": "EHRC"}])
    return s


@pytest.fixture
def triggered():
    return []


@pytest.fixture
def client(store, triggered):
    app = create_app(store=store, verifier=lambda t: t.replace("tok:", ""), trigger=lambda b: triggered.append(b) or True, client_id="test", service_origins=["https://svc.example.test"])
    return TestClient(app)


def hdr(email):
    return {"X-Id-Token": f"tok:{email}"}


class StubReader:
    """Replies from a script: one (extract, classify) pair per page, in call order (use workers=1)."""
    def __init__(self, extracts, classifies=()):
        self.e, self.c = list(extracts), list(classifies)

    def extract(self, jpeg):
        return self.e.pop(0)

    def classify(self, jpeg):
        return self.c.pop(0)
