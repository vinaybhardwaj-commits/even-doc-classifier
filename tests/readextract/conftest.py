import os, sys, json, threading, time
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.readextract.cost import CostMeter, Limiter
from classifier.readextract.engines import Engine
from classifier.readextract import schemas


def doc_json(cls="LAB_REPORT", name="Asha Rao", uhid="EH123456", date="2026-01-05", tests=True, **over):
    """Synthetic model answer (no real data)."""
    ident = {"uhid": uhid, "ip_number": None, "patient_name": name, "age_sex": "40/F", "hospital": "Test Hospital", "document_date": date}
    flds = {k: None for k in schemas.CLASS_FIELDS.get(cls, {})}
    for k, t in schemas.CLASS_FIELDS.get(cls, {}).items():
        flds[k] = date if t == "date" else ([] if t == "list" else None)
    if cls == "LAB_REPORT":
        flds["tests"] = [{"param_name": "Hemoglobin", "param_value": "12.1", "unit": "g/dL"}] if tests else []
    flds.update(over.pop("fields", {}))
    ident.update(over)
    return json.dumps({"identity": ident, "fields": flds})


class Fake(Engine):
    """Real Engine.invoke (limiter, meter, retry) over a scripted responder. responder(system, images, user_text, n) -> text | Exception."""
    def __init__(self, name, limiter, meter, responder, tok=(1000, 500), delay=0.0, **kw):
        kw.setdefault("sleep", lambda s: None)
        super().__init__(limiter, meter, **kw)
        self.name, self.responder, self.tok, self.delay = name, responder, tok, delay
        self.calls = []
        self.lk = threading.Lock()

    def _call(self, system, images, user_text, max_tokens=None):
        with self.lk:
            self.calls.append((system, len(images), user_text))
            self.max_tokens_seen = getattr(self, 'max_tokens_seen', []) + [max_tokens]
            n = len(self.calls)
        if self.delay:
            time.sleep(self.delay)
        r = self.responder(system, images, user_text, n)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, tuple):          # (text, 'truncated'): stopped at max_tokens
            return r[0], self.tok[0], self.tok[1], True
        return r, self.tok[0], self.tok[1]


@pytest.fixture
def env():
    meter, lim = CostMeter(), Limiter(24)
    return meter, lim
