import hashlib, json, pytest
import pymupdf as fitz
from fastapi.testclient import TestClient
from mrdcommon.store import MemoryStore
from upload.app import create_app
from upload.fake_google import FakeGoogle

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
    allow(s, [{"email": "scan@example.test", "role": "scanner", "site": "EHRC", "external": True},
              {"email": "rev@example.test", "role": "reviewer", "site": "EHRC", "external": True},
              {"email": "other@example.test", "role": "scanner", "site": "EHRC", "external": True}])
    return s


@pytest.fixture
def triggered():
    class T(list):
        late = None
    t = T(); t.late = []          # late: (batch, sha) for single-file triggers
    return t


@pytest.fixture
def fg():
    return FakeGoogle()


@pytest.fixture
def client(store, triggered, fg):
    app = create_app(store=store, oauth=fg.oauth(), trigger=lambda b, sha=None: (triggered.late.append((b, sha)) if sha else triggered.append(b)) or True, dev_trust=False, service_origins=["https://svc.example.test"])
    c = TestClient(app, base_url="https://svc.example.test", headers={"X-Requested-With": "mrd"})
    c.fg, c.oauth = fg, app.state.auth.oauth
    return c



from upload.auth import GoogleOAuth
_SIGNER = GoogleOAuth("test-client.apps.example", "test-jwt-secret-0123456789-abcdefghijklmnop")


def hdr(email, hd=None, **kw):
    """Headers carrying a valid session cookie for `email` (what the callback would have set). Staff emails need hd=even.in."""
    return {"Cookie": f"mrd_session={_SIGNER.sign_session(email, hd)}"}


class StubReader:
    """Replies from a script: one (extract, classify) pair per page, in call order (use workers=1)."""
    def __init__(self, extracts, classifies=()):
        self.e, self.c = list(extracts), list(classifies)

    def extract(self, jpeg):
        return self.e.pop(0)

    def classify(self, jpeg):
        return self.c.pop(0)
