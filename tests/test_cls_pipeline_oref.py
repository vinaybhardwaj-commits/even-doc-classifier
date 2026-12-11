"""Adversarial tests for classifier/pipeline (refuter, branch cls-pipeline-oref). Fakes only: no network, no real models.
Fixed in fix round 1 (see .bc/REPORT.md)."""
import collections, hashlib, json, os, sys, types
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from classifier.pipeline import common as C, stages as S, backends as B
from classifier.ingest import format_router

QUIET = lambda *a, **k: None
SHA = lambda n: f"{n:064x}"


def tiny_pdf(pages=1):
    import fitz
    d = fitz.open()
    for _ in range(pages): d.new_page(width=200, height=200)
    return d.tobytes()


class FlakyGCS:
    """First download of each object fails (transient 503), later ones succeed."""
    def __init__(self, blobs): self.blobs, self.seen = blobs, collections.Counter()
    def download(self, obj, dest):
        self.seen[obj] += 1
        if self.seen[obj] == 1: raise RuntimeError("503 gcs")
        open(dest, "wb").write(self.blobs[obj])


def _manifest(tmp_path, rows):
    m = tmp_path / "m.jsonl"; m.write_text("\n".join(json.dumps(r) for r in rows) + "\n"); return str(m)


# ------------------------------------------------------------------ resumability / data loss
def test_transient_fetch_failure_is_recovered_on_resume(tmp_path):
    pdf = tiny_pdf(2); sha = hashlib.sha256(pdf).hexdigest()
    man = _manifest(tmp_path, [{"status": "uploaded", "sha256": sha, "object": "o/1", "kind": "pdf"}])
    P = C.Paths(str(tmp_path / "b")); gcs = FlakyGCS({"o/1": pdf})
    for _ in range(2):                       # the documented recovery: re-run the same command
        S.fetch(P, man, gcs, log=QUIET); S.route(P, log=QUIET)
    assert os.path.exists(os.path.join(P.objects, sha))          # second fetch did get the object...
    assert len(C.page_ids(P.pages)) == 2                         # ...but its pages are never produced


def test_torn_tail_does_not_eat_next_row(tmp_path):
    p = str(tmp_path / "x.jsonl")
    open(p, "w").write(json.dumps({"id": "a", "form_code": "X"}) + "\n" + '{"id": "b", "form_co')
    with C.JsonlWriter(p) as w: w.write({"id": "c", "form_code": "Y"})
    assert "c" in C.ok_ids(p)


def test_report_labelled_excludes_unresolved(tmp_path):
    P = C.Paths(str(tmp_path / "b")); os.makedirs(P.pages)
    i = f"{SHA(1)}_0000"; open(os.path.join(P.pages, i + ".png"), "wb").write(b"x")
    open(P.tier1, "w").close(); open(P.tier2, "w").write(i + "\n")
    rep = S.assemble(P, log=QUIET)
    assert rep["decided_by"] == {"unresolved": 1}
    assert rep["labelled"] == 0 and rep["unlabelled"] == 1


# ------------------------------------------------------------------ identity: page ids must always point at the bytes they came from
def test_sha_mismatched_object_yields_no_pages(tmp_path):
    pdf = tiny_pdf(1); wrong = SHA(7)
    man = _manifest(tmp_path, [{"status": "uploaded", "sha256": wrong, "object": "o/1", "kind": "pdf"}])
    P = C.Paths(str(tmp_path / "b"))
    class GCS:
        def download(self, obj, dest): open(dest, "wb").write(pdf)     # bucket object no longer matches its manifest hash
    S.fetch(P, man, GCS(), log=QUIET); S.route(P, log=QUIET)
    assert C.page_ids(P.pages) == {}
    assert [r["quarantine"]["reason"] for r in C.read_jsonl(P.route_jsonl)] == ["sha_mismatch"]


def test_final_label_sha_and_page_come_from_page_id(tmp_path):
    P = C.Paths(str(tmp_path / "b")); os.makedirs(P.pages)
    ids = [f"{SHA(3)}_0000", f"{SHA(3)}_0011"]
    for i in ids: open(os.path.join(P.pages, i + ".png"), "wb").write(b"x")
    open(P.tier1, "w").write("".join(json.dumps({"id": i, "form_code": "F"}) + "\n" for i in ids)); open(P.tier2, "w").close()
    S.assemble(P, log=QUIET)
    rows = C.read_jsonl(P.final)
    assert [(r["sha256"], r["page"]) for r in rows] == [(SHA(3), 0), (SHA(3), 11)]


# ------------------------------------------------------------------ votes
def _votes(P, cheap, sonnet=None, opus=None, i="p"):
    os.makedirs(P.panel_dir, exist_ok=True)
    for m, a in list(zip(C.CHEAP, cheap)) + [("sonnet", sonnet), ("opus", opus)]:
        if a is None: continue
        row = {"id": i, "error": "x"} if a == "ERR" else {"id": i, "form_code": a}
        open(P.model_out(m), "a").write(json.dumps(row) + "\n")


def test_invalid_and_error_rows_never_decide(tmp_path):
    P = C.Paths(str(tmp_path / "b")); os.makedirs(P.pages)
    i = f"{SHA(1)}_0000"; open(os.path.join(P.pages, i + ".png"), "wb").write(b"x")
    open(P.tier1, "w").close(); open(P.tier2, "w").write(i + "\n")
    _votes(P, ["INVALID:A"] * 5 + ["ERR", "ERR"], "INVALID:A", "ERR", i=i)
    S.assemble(P, log=QUIET)
    (r,) = C.read_jsonl(P.final)
    assert r["form_code"] is None and r["decided_by"] == "unresolved"


def test_errors_stay_in_denominator(tmp_path):
    """5 valid A + 2 errors = 5/7 < 0.8: must escalate, not decide on 5/5."""
    P = C.Paths(str(tmp_path / "b")); os.makedirs(P.pages)
    i = f"{SHA(1)}_0000"; open(os.path.join(P.pages, i + ".png"), "wb").write(b"x")
    open(P.tier2, "w").write(i + "\n"); _votes(P, ["A"] * 5 + ["ERR", "ERR"], i=i)
    class Be:
        def model_caller(self, m, role): return lambda b, s, u: '{"form_code": "B"}'
    r = S.escalate(P, Be(), log=QUIET, sleep=lambda s: None, jpeg=lambda i: b"j")
    assert r["escalated"] == 1


# ------------------------------------------------------------------ Bedrock rules, hermetic (the builder's test needs botocore installed)
def test_bedrock_rules_hermetic(monkeypatch):
    seen = []
    class RT:
        def converse(self, **kw): seen.append(kw); return {"output": {"message": {"content": [{"text": '{"form_code": "X"}'}]}}}
    class Sess:
        def __init__(self, profile_name=None): self.p = profile_name
        def client(self, *a, **k): seen.append({"profile": self.p, "ua": k["config"].ua}); return RT()
    class Config:
        def __init__(self, **k): self.ua = k.get("user_agent_extra")
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(Session=Sess))
    monkeypatch.setitem(sys.modules, "botocore", types.ModuleType("botocore"))
    monkeypatch.setitem(sys.modules, "botocore.config", types.SimpleNamespace(Config=Config))
    be = B.RealBackends(); prompt, _ = S.catalogue()
    for name in ("opus", "sonnet"):
        for _ in range(2): be.model_caller(name, "classify")(b"\xff\xd8j", prompt, S.USER)
    sess = [s for s in seen if "profile" in s]; calls = [s for s in seen if "modelId" in s]
    assert {s["profile"] for s in sess} == {"bedrock"} and {s["ua"] for s in sess} == {"page-classifier"}
    assert len({json.dumps(c["system"]) for c in calls}) == 1                       # byte-identical system
    assert all(c["system"][-1] == {"cachePoint": {"type": "default"}} for c in calls)
    assert all("temperature" not in c["inferenceConfig"] and c["inferenceConfig"]["maxTokens"] == 600 for c in calls)


def test_catalogue_prompt_is_cached_object():
    assert S.catalogue()[0] is S.catalogue()[0]


# ------------------------------------------------------------------ concurrency / memory
def test_run_bounded_never_exceeds_budget_and_guard_runs_before_each_submit():
    import threading, time
    lock = threading.Lock(); st = {"in": 0, "peak": 0}; checks = []
    def fn(x):
        with lock: st["in"] += 1; st["peak"] = max(st["peak"], st["in"])
        time.sleep(0.002)
        with lock: st["in"] -= 1
        return x
    g = C.MemGuard(meminfo=lambda: checks.append(1) or (1 << 40))
    out = list(C.run_bounded(range(200), fn, 5, g))
    assert sorted(out) == list(range(200)) and st["peak"] <= 5 and len(checks) == 200


# ------------------------------------------------------------------ novelty never edits the catalogue
def test_novelty_does_not_touch_taxonomy(tmp_path):
    root = os.path.join(os.path.dirname(__file__), "..", "taxonomy")
    before = {f: os.path.getmtime(os.path.join(root, f)) for f in os.listdir(root)}
    P = C.Paths(str(tmp_path / "b")); os.makedirs(P.pages)
    ids = [f"{SHA(1)}_{k:04d}" for k in range(3)]
    for i in ids: open(os.path.join(P.pages, i + ".png"), "wb").write(b"x")
    open(P.titles, "w").write("".join(json.dumps({"id": i, "form_code": "OTHER", "printed_title": "A Totally Unknown Form Title"}) + "\n" for i in ids))
    class Cl:
        def converse(self, **kw):
            t = json.dumps({"decision": "existing", "existing_code": "X", "reason": "r"})
            return {"output": {"message": {"content": [{"text": t}]}}, "usage": {"inputTokens": 1, "outputTokens": 1}, "stopReason": "end_turn"}
    class Be:
        def proposal_client(self): return Cl()
    S.novelty(P, Be(), log=QUIET, small=lambda i: (b"\xff\xd8j", "jpeg"))
    assert {f: os.path.getmtime(os.path.join(root, f)) for f in os.listdir(root)} == before
    assert len(C.read_jsonl(P.proposals)) == 1
