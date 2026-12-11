"""Pipeline tests with fakes for GCS, Vertex and Bedrock. No network, no real models."""
import collections, json, os, sys, threading, time, types
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from classifier.pipeline import common as C, stages as S, cli, backends as B
import title_map

TM = title_map.load_title_map()
KNOWN_TITLE = next(t for t, f in TM.items() if f not in ("NOT_A_FORM_TITLE",) and len(t) > 4)
KNOWN_FORM = TM[KNOWN_TITLE]
LETTERHEAD = next(t for t, f in TM.items() if f == "NOT_A_FORM_TITLE" and len(t) >= 10)
FORMS = sorted({f for f in TM.values() if f != "NOT_A_FORM_TITLE"})
FA, FB = FORMS[0], FORMS[1]
SHA = lambda n: f"{n:064x}"


def png_bytes(n):
    import fitz
    pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8), False); pm.set_rect(pm.irect, (n % 256, (n * 7) % 256, (n * 13) % 256))
    return pm.tobytes("png")


def make_pages(P, specs):
    """specs: {page_id: printed_title}. Writes distinct PNGs; returns {png_bytes: page_id}."""
    os.makedirs(P.pages, exist_ok=True); by = {}
    for n, pid in enumerate(sorted(specs)):
        b = png_bytes(n + 1); open(os.path.join(P.pages, pid + ".png"), "wb").write(b); by[b] = pid
    return by


class Fake:
    """GCS + Vertex + Bedrock stand-in. Records calls, in-flight concurrency, regions per page."""
    def __init__(self, pages=None, titles=None, answers=None, fail=None, delay=0.0):
        self.by_png, self.titles, self.answers, self.fail = pages or {}, titles or {}, answers or {}, fail or {}
        self.downloads, self.title_calls, self.model_calls, self.regions_by_page = [], [], collections.Counter(), collections.defaultdict(set)
        self.lock, self.inflight, self.peak, self.delay, self.opus_calls = threading.Lock(), 0, 0, delay, []
        self.client = FakeOpusClient()
    def download(self, obj, dest):
        self.downloads.append(obj); open(dest, "wb").write(b"x")
    def _enter(self):
        with self.lock: self.inflight += 1; self.peak = max(self.peak, self.inflight)
        time.sleep(self.delay)
    def _leave(self):
        with self.lock: self.inflight -= 1
    def title_call(self, region, png):
        pid = self.by_png[png]
        with self.lock: self.title_calls.append((pid, region)); self.regions_by_page[pid].add(region)
        if self.fail.get(("title", pid), 0) > 0:
            self.fail[("title", pid)] -= 1; raise RuntimeError("503 vertex")
        return json.dumps({"form_code": "OTHER", "printed_title": self.titles.get(pid, "")})
    def model_caller(self, name, role="classify"):
        def call(b, system, user):
            pid = b.decode(); self._enter()
            try:
                with self.lock: self.model_calls[(name, pid)] += 1
                f = self.fail.get((name, pid), 0)
                if f > 0:
                    self.fail[(name, pid)] -= 1; raise RuntimeError("throttled")
                if f == -1: raise RuntimeError("always fails")
                a = self.answers[name][pid] if isinstance(self.answers[name], dict) else self.answers[name]
                return json.dumps({"form_code": a})
            finally: self._leave()
        return call
    def proposal_client(self): return self.client


class FakeOpusClient:
    def __init__(self): self.reqs = []
    def converse(self, **kw):
        self.reqs.append(kw)
        txt = json.dumps({"decision": "new", "existing_code": "", "reason": "x", "new": {"code": "NEW_FORM", "title": "T", "family": "OTHER", "l1_class": "OTHER", "pulse_class": "OTHER", "title_variants": ["T"], "untitled_look": "l"}})
        return {"output": {"message": {"content": [{"text": txt}]}}, "usage": {"inputTokens": 100, "outputTokens": 50}, "stopReason": "end_turn"}


def batch(tmp_path, specs):
    P = C.Paths(str(tmp_path / "b")); os.makedirs(P.d, exist_ok=True)
    return P, make_pages(P, specs)


IDJ = lambda i: i.encode()
NOSLEEP = dict(sleep=lambda s: None, jpeg=IDJ)


def pid(n, idx=0): return f"{SHA(n)}_{idx:04d}"


# ------------------------------------------------------------------ fetch / route
def test_fetch_resumable_and_status_filter(tmp_path):
    P = C.Paths(str(tmp_path / "b")); man = tmp_path / "m.jsonl"
    rows = [{"status": "uploaded", "sha256": SHA(1), "object": "o/1", "kind": "pdf"}, {"status": "exists", "sha256": SHA(2), "object": "o/2"},
            {"status": "failed", "sha256": SHA(3), "object": "o/3"}, {"status": "uploaded", "sha256": SHA(1), "object": "o/1"}]
    man.write_text("\n".join(json.dumps(r) for r in rows))
    be = Fake(); r = S.fetch(P, str(man), be, log=lambda *a: None)
    assert sorted(be.downloads) == ["o/1", "o/2"] and r["listed"] == 2
    assert sorted(os.listdir(P.objects)) == [SHA(1), SHA(2)]
    be2 = Fake(); S.fetch(P, str(man), be2, log=lambda *a: None)
    assert be2.downloads == []                                       # second run downloads nothing
    assert {json.loads(l)["kind"] for l in open(P.route_manifest)} == {"pdf", "unknown"}


def test_route_skips_when_all_routed(tmp_path):
    P = C.Paths(str(tmp_path / "b")); os.makedirs(P.routed); calls = []
    open(P.route_manifest, "w").write(json.dumps({"sha256": SHA(1), "kind": "pdf"}) + "\n")
    def router(man, objs, out, w):
        calls.append(1); os.makedirs(P.pages, exist_ok=True)
        open(P.route_jsonl, "w").write(json.dumps({"sha256": SHA(1), "pages": [], "quarantine": {"reason": "encrypted_pdf"}}) + "\n")
    r = S.route(P, router=router, log=lambda *a: None); S.route(P, router=router, log=lambda *a: None)
    assert len(calls) == 1 and r["quarantined"] == {"encrypted_pdf": 1}


# ------------------------------------------------------------------ titles
def test_region_split_is_disjoint_and_covers_everything(tmp_path):
    specs = {pid(n, i): KNOWN_TITLE for n in range(1, 31) for i in range(2)}
    P, by = batch(tmp_path, specs); be = Fake(by, specs)
    S.titles(P, be, regions=("asia-south1", "asia-southeast1"), workers_per_region=4, log=lambda *a: None, sleep=lambda s: None)
    assert set(be.regions_by_page) == set(specs) and all(len(r) == 1 for r in be.regions_by_page.values())   # no page in two regions
    assert {r for rs in be.regions_by_page.values() for r in rs} == {"asia-south1", "asia-southeast1"}
    assert len(be.title_calls) == len(specs)


def test_titles_retry_errors_and_resume(tmp_path):
    specs = {pid(n): KNOWN_TITLE for n in range(1, 6)}
    P, by = batch(tmp_path, specs); bad = pid(3)
    be = Fake(by, specs, fail={("title", bad): 3})                    # first pass: 3 attempts fail -> error row; pass 2 succeeds
    r = S.titles(P, be, workers_per_region=2, log=lambda *a: None, sleep=lambda s: None)
    assert r["missing"] == 0 and r["passes"] == 2
    assert any("error" in x for x in C.read_jsonl(P.titles)) and bad in S.title_rows(P)
    n = len(be.title_calls); S.titles(P, be, workers_per_region=2, log=lambda *a: None, sleep=lambda s: None)
    assert len(be.title_calls) == n                                  # nothing re-sent


def test_titles_give_up_after_three_passes(tmp_path):
    specs = {pid(1): KNOWN_TITLE}; P, by = batch(tmp_path, specs)
    be = Fake(by, specs, fail={("title", pid(1)): 99})
    r = S.titles(P, be, log=lambda *a: None, sleep=lambda s: None)
    assert r["missing"] == 1 and r["passes"] == 3 and len(be.title_calls) == 9
    S.tier(P, log=lambda *a: None); assert S.read_ids(P.tier2) == [pid(1)]   # an unread page still reaches the panel


# ------------------------------------------------------------------ tier
def test_tier_split(tmp_path):
    specs = {pid(1): KNOWN_TITLE, pid(2): "", pid(3): LETTERHEAD, pid(4): "SOMETHING UNKNOWN HERE"}
    P, by = batch(tmp_path, specs); S.titles(P, Fake(by, specs), log=lambda *a: None, sleep=lambda s: None)
    r = S.tier(P, log=lambda *a: None)
    assert r == {"tier1": 1, "tier2": 3}
    assert [json.loads(l)["form_code"] for l in open(P.tier1)] == [KNOWN_FORM]


# ------------------------------------------------------------------ panel concurrency, errors, memory
def panel_setup(tmp_path, n, answers_fn, **fk):
    specs = {pid(i): "" for i in range(1, n + 1)}
    P, by = batch(tmp_path, specs); open(P.tier2, "w").write("\n".join(sorted(specs)) + "\n")
    ans = {m: {p: answers_fn(m, p) for p in specs} for m in C.CHEAP + C.ESCALATE}
    return P, Fake(by, answers=ans, **fk)


def test_global_concurrency_budget_is_respected(tmp_path):
    P, be = panel_setup(tmp_path, 12, lambda m, p: FA, delay=0.01)
    S.panel(P, be, concurrency=5, log=lambda *a: None, **NOSLEEP)
    assert 1 < be.peak <= 5                                          # 7 models x 12 pages, never more than 5 in flight in total
    assert sum(be.model_calls.values()) == 7 * 12


def test_memory_guard_pauses_new_work(tmp_path):
    P, be = panel_setup(tmp_path, 3, lambda m, p: FA)
    seq = iter([1_000_000, 1_000_000, 9_000_000]); waits = []
    g = C.MemGuard(4.0, meminfo=lambda: next(seq, 99_000_000), sleep=lambda s: waits.append(s))
    S.panel(P, be, concurrency=4, guard=g, log=lambda *a: None, **NOSLEEP)
    assert g.waits == 2 and len(waits) == 2 and sum(be.model_calls.values()) == 21   # 4 GB = 4,194,304 kB; two low readings paused, then all ran


def test_error_rows_retried_and_never_a_vote(tmp_path):
    P, be = panel_setup(tmp_path, 1, lambda m, p: FA, fail={("kimi", pid(1)): -1, ("qwen3vl", pid(1)): 3})
    S.panel(P, be, log=lambda *a: None, **NOSLEEP)
    rows = C.read_jsonl(P.model_out("kimi"))
    assert rows and all("error" in r for r in rows) and len(rows) == 3          # 3 passes, then give up
    assert be.model_calls[("kimi", pid(1))] == 9
    assert len([r for r in C.read_jsonl(P.model_out("qwen3vl")) if "error" not in r]) == 1   # transient failure recovered in pass 2
    V = S.votes(P, C.CHEAP); assert pid(1) not in V["kimi"]
    # 6 of 7 agree = 0.857 of ALL seven: still cheap-decided, but agreement shows the missing vote is not counted for it
    S.escalate(P, be, log=lambda *a: None, **NOSLEEP)  # no escalation expected
    assert S.read_ids(P.escalate_ids) == []
    r = S.assemble(P, log=lambda *a: None); assert r["decided_by"] == {"panel_cheap": 1}
    assert json.loads(open(P.final).readline())["agreement"] == 0.857


def test_panel_resumable(tmp_path):
    P, be = panel_setup(tmp_path, 4, lambda m, p: FA)
    S.panel(P, be, log=lambda *a: None, **NOSLEEP); n = sum(be.model_calls.values())
    S.panel(P, be, log=lambda *a: None, **NOSLEEP); assert sum(be.model_calls.values()) == n
    open(P.model_out("kimi"), "a").write('{"id": "torn')                       # killed mid-write
    S.panel(P, be, log=lambda *a: None, **NOSLEEP); assert sum(be.model_calls.values()) == n


# ------------------------------------------------------------------ escalate + assemble
def test_escalation_and_final_counts(tmp_path):
    def ans(m, p):
        n = int(p.split("_")[0], 16)
        if n == 1: return FA                                           # unanimous: panel_cheap
        if n == 2: return FA if m in ("gflash", "glite", "kimi", "qwen3vl", "gemma3", "sonnet", "opus") else FB   # 5/7 cheap = .71 -> escalate; 7/9 full -> panel_full
        if n == 3: return {"gflash": FA, "glite": FA, "kimi": FA, "qwen3vl": FB, "gemma3": FB, "mistral3": "DISCHARGE_X", "novapro": FB, "sonnet": FB, "opus": FA}[m]   # 4/9 = .44 -> opus vote
    specs = {pid(i): "" for i in (1, 2, 3)}; specs[pid(4)] = KNOWN_TITLE
    P, by = batch(tmp_path, specs); be = Fake(by, specs, answers={m: {p: ans(m, p) for p in specs if p != pid(4)} for m in C.CHEAP + C.ESCALATE})
    S.titles(P, be, log=lambda *a: None, sleep=lambda s: None); S.tier(P, log=lambda *a: None)
    be.titles = None
    S.panel(P, be, log=lambda *a: None, **NOSLEEP); r = S.escalate(P, be, log=lambda *a: None, **NOSLEEP)
    assert sorted(S.read_ids(P.escalate_ids)) == [pid(2), pid(3)] and r["escalated"] == 2
    assert {m for (m, p) in be.model_calls if m in C.ESCALATE} == {"sonnet", "opus"} and not any(p == pid(1) for (m, p) in be.model_calls if m in C.ESCALATE)
    rep = S.assemble(P, log=lambda *a: None)
    assert rep["decided_by"] == {"title_rule": 1, "panel_cheap": 1, "panel_full": 1, "opus_vote": 1} and rep["pages"] == rep["labelled"] == 4 and rep["unlabelled"] == 0
    rows = {json.loads(l)["id"]: json.loads(l) for l in open(P.final)}
    assert rows[pid(3)]["form_code"] == FA and rows[pid(2)]["form_code"] == FA
    r4 = rows[pid(4)]; assert r4 == {"id": pid(4), "sha256": SHA(4), "page": 0, "form_code": KNOWN_FORM, "decided_by": "title_rule", "agreement": 1.0}
    assert json.load(open(P.report))["decided_by"]["opus_vote"] == 1


def test_opus_error_row_is_not_a_vote(tmp_path):
    specs = {pid(1): ""}; P, by = batch(tmp_path, specs); open(P.tier2, "w").write(pid(1) + "\n")
    split = {"gflash": FA, "glite": FB, "kimi": FA, "qwen3vl": FB, "gemma3": "OTHER", "mistral3": "OTHER2", "novapro": FB, "sonnet": FA, "opus": FB}
    be = Fake(by, answers={m: {pid(1): c} for m, c in split.items()}, fail={("opus", pid(1)): -1})
    S.panel(P, be, log=lambda *a: None, **NOSLEEP); S.escalate(P, be, log=lambda *a: None, **NOSLEEP)
    S.assemble(P, log=lambda *a: None); r = json.loads(open(P.final).readline())
    assert r["decided_by"] == "panel_fallback" and r["form_code"] in (FA, FB)    # never labelled opus_vote without an Opus vote
    assert all("error" in x for x in C.read_jsonl(P.model_out("opus")))


# ------------------------------------------------------------------ Bedrock rules (real caller, fake boto3)
def test_bedrock_claude_rules(monkeypatch):
    seen = []
    class RT:
        def converse(self, **kw): seen.append(kw); return {"output": {"message": {"content": [{"text": '{"form_code": "X"}'}]}}}
    class Sess:
        def __init__(self, profile_name=None): seen.append({"profile": profile_name})
        def client(self, *a, **k): return RT()
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(Session=Sess))
    monkeypatch.setitem(sys.modules, "botocore", types.ModuleType("botocore"))          # hermetic: no botocore needed on the host
    monkeypatch.setitem(sys.modules, "botocore.config", types.SimpleNamespace(Config=lambda **k: None))
    be = B.RealBackends()
    prompt, _ = S.catalogue()
    for name in ("opus", "sonnet", "kimi"):
        be.model_caller(name, "classify")(b"\xff\xd8jpg", prompt, S.USER); be.model_caller(name, "classify")(b"\xff\xd8jpg", prompt, S.USER)
    calls = [s for s in seen if "modelId" in s]
    opus = [c for c in calls if "opus" in c["modelId"]]
    assert len(opus) == 2 and all(c["inferenceConfig"] == {"maxTokens": 600} for c in opus)       # no temperature for Anthropic
    sonnet = [c for c in calls if "sonnet" in c["modelId"]]; assert all(c["inferenceConfig"]["maxTokens"] == 600 and "temperature" not in c["inferenceConfig"] for c in sonnet)
    assert opus[0]["system"] == opus[1]["system"] and opus[0]["system"][-1] == {"cachePoint": {"type": "default"}} and len(opus[0]["system"]) == 2
    kimi = [c for c in calls if "kimi" in c["modelId"]]; assert kimi[0]["inferenceConfig"]["temperature"] == 0 and "cachePoint" not in json.dumps(kimi[0]["system"])
    assert {s["profile"] for s in seen if "profile" in s} == {"bedrock"}


def test_opus_pipeline_caller_gets_600(tmp_path):
    cfg = B.pipeline_config(); assert B.panel_decide.max_tokens_for("opus", "classify", cfg["call"]["max_tokens"]) == 600
    assert B.panel_decide.max_tokens_for("sonnet", "classify", cfg["call"]["max_tokens"]) == 600


# ------------------------------------------------------------------ novelty
def test_novelty_groups_and_resume(tmp_path):
    U1, U2 = "ZZ PRINTED UNKNOWN TITLE", "ANOTHER UNKNOWN FORM TITLE"
    specs = {pid(1): U1, pid(2): U1, pid(3): U1, pid(4): U2, pid(5): "SHORT", pid(6): "SHORT", pid(7): LETTERHEAD, pid(8): LETTERHEAD, pid(9): KNOWN_TITLE, pid(10): KNOWN_TITLE}
    P, by = batch(tmp_path, specs); be = Fake(by, specs); S.titles(P, be, log=lambda *a: None, sleep=lambda s: None)
    g = S.unknown_titles(P); assert list(g) == [U1]                    # U2 has 1 page, SHORT < 10 chars, letterhead and known titles excluded
    r = S.novelty(P, be, log=lambda *a: None, small=lambda i: (png_bytes(1), "png"))
    assert r["proposed"] == 1 and len(be.client.reqs) == 1
    req = be.client.reqs[0]; assert req["system"][-1] == {"cachePoint": {"type": "default"}} and req["inferenceConfig"] == {"maxTokens": 2500} and "temperature" not in req["inferenceConfig"]
    row = C.read_jsonl(P.proposals)[0]; assert row["raw_title"] == U1 and row["n_pages"] == 3 and row["decision"] == "new"
    S.novelty(P, be, log=lambda *a: None, small=lambda i: (png_bytes(1), "png")); assert len(be.client.reqs) == 1
    assert not os.path.exists(os.path.join(os.path.dirname(P.d), "taxonomy"))


# ------------------------------------------------------------------ key
def test_key_sample_and_scoring(tmp_path):
    rows = [{"id": pid(i), "form_code": FA, "decided_by": "title_rule"} for i in range(1, 41)] + \
           [{"id": pid(i), "form_code": FA, "decided_by": "panel_cheap"} for i in range(41, 71)] + \
           [{"id": pid(i), "form_code": FA, "decided_by": "opus_vote"} for i in range(71, 81)]
    s = S.key_sample(rows, 20, seed=1); c = collections.Counter(s.values())
    assert len(s) == 20 or abs(len(s) - 20) <= 1; assert c["title_rule"] == 10 and c["panel_cheap"] >= 1 and c["opus_vote"] >= 1
    assert S.key_sample(rows, 20, seed=1) == s                                         # reproducible
    P, by = batch(tmp_path, {r["id"]: "" for r in rows}); open(P.final, "w").write("\n".join(json.dumps(r) for r in rows))
    ans = lambda p: FB if int(p.split("_")[0], 16) % 10 == 0 else FA
    be = Fake(by, answers={"opus": {r["id"]: ans(r["id"]) for r in rows}})
    S.key(P, be, n=20, log=lambda *a: None, **NOSLEEP)
    sc = json.load(open(P.key_score))["by_decided_by"]
    assert sc["title_rule"]["n"] == 10 and sc["title_rule"]["independent"] and not sc["opus_vote"]["independent"]
    lo, hi = sc["title_rule"]["ci95"]; assert lo < sc["title_rule"]["accuracy"] < hi
    assert C.wilson(94, 96) == pytest.approx((0.9271, 0.9942), abs=0.002)               # matches the RCR key 97.9% (92.7-99.4)


# ------------------------------------------------------------------ end to end via the CLI function
def test_run_end_to_end_and_rerun_is_free(tmp_path):
    specs = {pid(n): (KNOWN_TITLE if n % 2 else "") for n in range(1, 9)}
    P = C.Paths(str(tmp_path / "b")); os.makedirs(P.d)
    man = tmp_path / "m.jsonl"; man.write_text(json.dumps({"status": "uploaded", "sha256": SHA(1), "object": "o/1", "kind": "pdf"}) + "\n")
    by = {}
    def router(m, o, out, w):
        by.update(make_pages(P, specs)); os.makedirs(P.routed, exist_ok=True)
        open(P.route_jsonl, "w").write(json.dumps({"sha256": SHA(1), "pages": [], "quarantine": None}) + "\n")
    be = Fake(by, specs, answers={m: {p: FA for p in specs} for m in C.CHEAP + C.ESCALATE})
    be.by_png = by
    kw = dict(backends=be, router=router, log=lambda *a: None, sleep=lambda s: None)
    orig = S.C.jpeg_for_model; S.C.jpeg_for_model = lambda path: os.path.basename(path)[:-4].encode()
    try:
        info = cli.run(P.d, str(man), **kw)
        n = (len(be.title_calls), sum(be.model_calls.values()), len(be.downloads)); assert n[0] == 8 and n[1] == 4 * 7
        rep = json.load(open(P.report)); assert rep["decided_by"] == {"title_rule": 4, "panel_cheap": 4} and rep["pages"] == 8
        cli.run(P.d, str(man), **kw)
        assert (len(be.title_calls), sum(be.model_calls.values()), len(be.downloads)) == n
    finally: S.C.jpeg_for_model = orig
    with pytest.raises(SystemExit): cli.run(P.d, None, stages=["fetch"], **kw)
    with pytest.raises(SystemExit): cli.run(P.d, None, stages=["bogus"], **kw)


# ------------------------------------------------------------------ fix round 1
def test_fix_bad_sha_rows_skipped(tmp_path):
    P = C.Paths(str(tmp_path / "b")); man = tmp_path / "m.jsonl"
    man.write_text(json.dumps({"status": "uploaded", "sha256": "../../etc/x", "object": "o/1"}) + "\n")
    be = Fake(); r = S.fetch(P, str(man), be, log=lambda *a: None)
    assert be.downloads == [] and r["bad_sha"] == 1


def test_fix_few_votes_is_unresolved_not_fallback(tmp_path):
    specs = {pid(1): ""}; P, by = batch(tmp_path, specs); open(P.tier2, "w").write(pid(1) + "\n")
    be = Fake(by, answers={"gflash": {pid(1): FA}}, fail={(m, pid(1)): -1 for m in C.CHEAP[1:] + C.ESCALATE})
    be.answers.update({m: {pid(1): FA} for m in C.CHEAP + C.ESCALATE})
    S.panel(P, be, log=lambda *a: None, **NOSLEEP); S.escalate(P, be, log=lambda *a: None, **NOSLEEP)
    S.assemble(P, log=lambda *a: None); r = json.loads(open(P.final).readline())
    assert r["decided_by"] == "unresolved" and r["form_code"] is None


def test_fix_key_sample_never_exceeds_n():
    rows = [{"id": pid(i), "form_code": FA, "decided_by": d} for d, rng in (("title_rule", range(1, 50)), ("a", range(50, 52)), ("b", range(52, 54)), ("c", range(54, 56)), ("d", range(56, 58))) for i in rng]
    assert len(S.key_sample(rows, 4)) <= 4 and len(S.key_sample(rows, 6)) <= 6


def test_fix_letterhead_shape_skipped():
    assert S.looks_like_letterhead("NEW CITY HOSPITALS PVT LTD") and not S.looks_like_letterhead("ZZ PRINTED UNKNOWN TITLE")


def test_fix_session_check_runs_before_bedrock_stages(tmp_path):
    class BadBe(Fake):
        def check_session(self): raise SystemExit("session mismatch")
    with pytest.raises(SystemExit): cli.run(str(tmp_path / "b"), None, stages=["panel"], backends=BadBe(), log=lambda *a: None)
