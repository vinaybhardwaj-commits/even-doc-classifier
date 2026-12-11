import json, os
from classifier.run.config import Ctx, read_jsonl
from classifier.run import read_stage
from classifier.readextract.cost import BudgetExceeded

SHA = "a" * 64
SHB = "b" * 64


def pg(sha, i, code="DISCHARGE_SUMMARY", **kw):
    return {"id": f"{sha}_{i:04d}", "sha256": sha, "page": i, "path": f"/x/{sha[:4]}_{i}.png", "form_code": code, "blank": False, "vendor": "v", **kw}


def row(sha, i, engine="max-sonnet", **kw):
    return {"page_id": f"{sha}_{i:04d}", "engine": engine, "transcription": f"text {i}", "fields": {"doctor_name": "Dr A"},
            "identity": {"patient_name": "Pat One", "uhid": "U1"}, **kw}


def wj(path, rows, raw_tail=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write((r if isinstance(r, str) else json.dumps(r)) + "\n")
        f.write(raw_tail)


def mk(tmp_path, pages, **kw):
    ctx = Ctx(out=str(tmp_path / "o"), hospital="EHRC", log=lambda *a: None, **kw)
    wj(ctx.pages_jsonl, pages)
    return ctx


def kinds(ctx):
    return [(r["kind"], r.get("id") or r.get("doc_id")) for r in read_jsonl(ctx.read_out)]


def test_ingest_converts_and_is_idempotent(tmp_path):
    pages = [pg(SHA, 0), pg(SHA, 1, "BLANK_TEMPLATE"), pg(SHA, 2, blank=True)]
    ctx = mk(tmp_path, pages, readers=["max-lanes"], max_lanes_glob=str(tmp_path / "m" / "out_*.jsonl"))
    wj(str(tmp_path / "m" / "out_1.jsonl"), [row(SHA, 0), row(SHA, 1)])
    s = read_stage.run(ctx)
    recs = read_jsonl(ctx.read_out)
    reads = [r for r in recs if r["kind"] == "read"]
    exts = [r for r in recs if r["kind"] == "extract"]
    assert len(reads) == 1 and len(exts) == 1
    assert reads[0]["engine"] == "max-sonnet" and reads[0]["route_reason"] == "external:max-lanes" and reads[0]["cost_usd"] == 0
    assert exts[0]["cls"] == "DISCHARGE_SUMMARY" and f"{SHA}_0000" in exts[0]["page_ids"]
    assert exts[0]["identity"]["patient_name"]
    assert s["pages_pending"] == 0 and s["pages_not_readable"] == 2 and s["docs_extracted"] == 1
    before = open(ctx.read_out).read()
    read_stage.run(ctx)
    assert open(ctx.read_out).read() == before


def test_partial_coverage_pending_torn_malformed_duplicate(tmp_path):
    pages = [pg(SHA, 0), pg(SHB, 0), pg(SHB, 1)]
    ctx = mk(tmp_path, pages, readers=["max-lanes"], max_lanes_glob=str(tmp_path / "m" / "*.jsonl"))
    good = row(SHA, 0)
    dup_old = row(SHB, 0, transcription="old")
    dup_new = row(SHB, 0, transcription="new")
    bad = {"page_id": f"{SHB}_0001", "engine": "max-opus", "transcription": 5}
    wj(str(tmp_path / "m" / "a.jsonl"), [good, dup_old, dup_new, bad], raw_tail='{"page_id": "torn')
    s = read_stage.run(ctx)
    reads = {r["id"]: r for r in read_jsonl(ctx.read_out) if r["kind"] == "read"}
    assert reads[f"{SHB}_0000"]["text"] == "new"
    assert s["readers"]["max-lanes"]["malformed_rows"] == 2
    pend = read_jsonl(ctx.read_pending)
    assert pend == [{"id": f"{SHB}_0001", "reason": "no_reader"}]
    # doc B is incomplete -> no extract for it; doc A has one
    assert sum(1 for k, _ in kinds(ctx) if k == "extract") == 1
    # the missing row arrives later: completed, nothing written twice
    wj(str(tmp_path / "m" / "b.jsonl"), [row(SHB, 1)])
    s = read_stage.run(ctx)
    assert read_jsonl(ctx.read_pending) == []
    ks = kinds(ctx)
    assert len(ks) == len(set(ks)) == 5 and sum(1 for k, _ in ks if k == "extract") == 2


def test_reader_order_and_modal_slot(tmp_path):
    pages = [pg(SHA, 0), pg(SHA, 1)]
    ctx = mk(tmp_path, pages, readers=["modal-ft", "max-lanes"], max_lanes_glob=str(tmp_path / "m.jsonl"), modal_ft_glob=str(tmp_path / "f.jsonl"))
    wj(str(tmp_path / "m.jsonl"), [row(SHA, 0), row(SHA, 1)])
    wj(str(tmp_path / "f.jsonl"), [row(SHA, 0, engine="modal-ft")])
    s = read_stage.run(ctx)
    reads = {r["id"]: r for r in read_jsonl(ctx.read_out) if r["kind"] == "read"}
    assert reads[f"{SHA}_0000"]["engine"] == "modal-ft" and reads[f"{SHA}_0000"]["route_reason"] == "external:modal-ft"
    assert reads[f"{SHA}_0001"]["route_reason"] == "external:max-lanes"
    assert s["pages_by_reader"] == {"modal-ft": 1, "max-lanes": 1}


def test_slot_not_configured(tmp_path):
    ctx = mk(tmp_path, [pg(SHA, 0)], readers=["max-lanes"])
    s = read_stage.run(ctx)
    assert s["readers"]["max-lanes"]["status"] == "not configured"
    assert read_jsonl(ctx.read_pending) == [{"id": f"{SHA}_0000", "reason": "no_reader"}]


def test_bedrock_disabled_makes_no_call(tmp_path):
    ctx = mk(tmp_path, [pg(SHA, 0)], readers=["bedrock"], max_usd=0)
    def boom(*a):
        raise AssertionError("factory must not be called")
    read_stage.run(ctx, runner_factory=boom)
    assert read_jsonl(ctx.read_pending) == [{"id": f"{SHA}_0000", "reason": "bedrock_disabled"}]


class FakeRunner:
    """Reserves cost on the shared meter per page, as engines do; stops when the budget refuses."""
    def __init__(self, ctx, meter, per):
        self.ctx, self.meter, self.per, self.seen = ctx, meter, per, []

    def run(self, pages, labels, l1s=None):
        self.seen = [p["id"] for p in pages]
        stopped = False
        with open(self.ctx.read_out, "a") as f:
            for p in pages:
                try:
                    self.meter.reserve(self.per)
                except BudgetExceeded:
                    stopped = True
                    break
                self.meter.settle(self.per, "sonnet", self.per)
                f.write(json.dumps({"kind": "read", "id": p["id"], "doc_id": p["id"], "engine": "sonnet", "route_reason": "printed", "text": "t", "cost_usd": self.per}) + "\n")
        return {"stopped_on_budget": stopped}


def test_bedrock_only_uncovered_and_budget_cap(tmp_path):
    pages = [pg(SHA, 0), pg(SHB, 0), pg(SHB, 1), pg("c" * 64, 0)]
    ctx = mk(tmp_path, pages, readers=["max-lanes", "bedrock"], max_usd=0.25, max_lanes_glob=str(tmp_path / "m.jsonl"))
    wj(str(tmp_path / "m.jsonl"), [row(SHA, 0)])
    made = []
    def factory(c, meter, lim):
        r = FakeRunner(c, meter, 0.1)
        made.append(r)
        return r
    s = read_stage.run(ctx, runner_factory=factory)
    assert f"{SHA}_0000" not in made[0].seen and len(made[0].seen) == 3
    assert s["cost_usd"] <= 0.25 + 1e-9 and s["cost_usd"] == 0.2
    assert read_jsonl(ctx.read_pending) == [{"id": pages[3]["id"], "reason": "bedrock_incomplete"}]
    # a second run starts from the prior spend: only 0.05 left, so nothing more is bought
    read_stage.run(ctx, runner_factory=factory)
    assert read_stage.run(ctx, runner_factory=factory)["cost_usd"] <= 0.25 + 1e-9


def test_bedrock_meter_starts_from_run_ledger_and_charges_it(tmp_path):
    from classifier.run import ledger as LG
    pages = [pg(SHA, 0), pg(SHB, 0)]
    ctx = mk(tmp_path, pages, readers=["bedrock"], max_usd=0.25)
    LG.for_ctx(ctx).charge("classify.titles", 0.15)                       # spent earlier in the run: only 0.10 left for the reader
    made = []
    def factory(c, meter, lim): made.append(meter.spent); return FakeRunner(c, meter, 0.06)
    s = read_stage.run(ctx, runner_factory=factory)
    assert made[0] == 0.15 and s["cost_usd"] == 0.06                  # one page fits (0.15+0.06 <= 0.25), the second would not
    assert LG.for_ctx(ctx).by_stage() == {"classify.titles": 0.15, "read": 0.06}
    read_stage.run(ctx, runner_factory=factory); assert LG.for_ctx(ctx).by_stage()["read"] == 0.06     # a rerun adds nothing twice
