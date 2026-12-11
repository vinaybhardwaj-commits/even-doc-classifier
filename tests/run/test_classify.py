"""route/classify stages and the student gate with fakes. No network, no models."""
import json, os, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import classify, student_gate, novelty_report
from classifier.run.student_gate import StudentGate
from classifier.run.config import Ctx, read_jsonl, write_jsonl_atomic
import classifier.pipeline  # puts classifier/ on sys.path
import title_map

TM = title_map.load_title_map()
KNOWN_TITLE = next(t for t, f in TM.items() if f != "NOT_A_FORM_TITLE" and len(t) > 4)
KNOWN_FORM = TM[KNOWN_TITLE]
SHA = lambda n: f"{n:064x}"


def png(n):
    import fitz
    pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8), False); pm.set_rect(pm.irect, (n * 5 % 256, 9, 9)); return pm.tobytes("png")


def fake_router(manifest, objects, routed, workers):
    rows = [json.loads(l) for l in open(manifest)]; os.makedirs(os.path.join(routed, "pages"), exist_ok=True)
    with open(os.path.join(routed, "route.jsonl"), "w") as f:
        for n, r in enumerate(rows):
            open(os.path.join(routed, "pages", r["sha256"] + "_0000.png"), "wb").write(png(n + 1)); f.write(json.dumps({"sha256": r["sha256"], "pages": 1}) + "\n")


def setup(tmp, n=3, **kw):
    objs = tmp / "objs"; objs.mkdir(); out = tmp / "out"
    ing = out / "ingest"; ing.mkdir(parents=True); rows = []
    for i in range(1, n + 1):
        (objs / SHA(i)).write_bytes(b"x"); rows.append({"rel": f"EVEN RACE COURSE ROAD/V{i}/f.pdf", "sha256": SHA(i), "kind": "pdf", "object": f"objects/{SHA(i)}.pdf", "status": "exists", "vendor": f"V{i}"})
    write_jsonl_atomic(str(ing / "manifest.jsonl"), rows)
    return Ctx(out=str(out), hospital="EHRC", source="x", objects_dir=str(objs), log=lambda *a: None, **kw)


def seed_titles(c, titles):
    write_jsonl_atomic(os.path.join(c.work, "titles.jsonl"), [{"id": i, "form_code": "X", "printed_title": t} for i, t in titles.items()])


class Boom:
    def __getattr__(self, n): raise AssertionError("backend used: " + n)


def test_route_uses_local_objects(tmp_path):
    c = setup(tmp_path); info = classify.run_route(c, router=fake_router)
    assert info["route"]["pages"] == 3 and os.path.islink(os.path.join(c.work, "objects", SHA(1))) or os.path.exists(os.path.join(c.work, "objects", SHA(1)))


def test_rule2_no_spend(tmp_path):
    c = setup(tmp_path); classify.run_route(c, router=fake_router)
    seed_titles(c, {SHA(1) + "_0000": KNOWN_TITLE, SHA(2) + "_0000": "SOMETHING NEW"})   # page 3 has no title at all
    info = classify.run_classify(c, backends=Boom())       # an injected backend must be ignored: max_usd == 0
    pages = {r["id"]: r for r in read_jsonl(c.pages_jsonl)}
    assert pages[SHA(1) + "_0000"]["decided_by"] == "title_rule" and pages[SHA(1) + "_0000"]["form_code"] == KNOWN_FORM
    assert pages[SHA(1) + "_0000"]["vendor"] == "V1" and pages[SHA(1) + "_0000"]["family"]
    assert pages[SHA(2) + "_0000"]["decided_by"] == "pending_model" and pages[SHA(3) + "_0000"]["decided_by"] == "pending_model"
    assert not os.path.exists(os.path.join(c.work, "panel")) or not os.listdir(os.path.join(c.work, "panel"))
    assert info["pages"]["decided_by"] == {"title_rule": 1, "pending_model": 2}


class FakeBe:
    def __init__(self): self.titles = 0; self.models = 0
    def title_call(self, region, b): self.titles += 1; return json.dumps({"form_code": KNOWN_FORM, "printed_title": KNOWN_TITLE})
    def model_caller(self, name, role):
        def call(*a): self.models += 1; return json.dumps({"form_code": KNOWN_FORM})
        return call
    def download(self, *a): raise FileNotFoundError


def test_paid_runs_titles(tmp_path):
    c = setup(tmp_path, n=1, max_usd=5.0); classify.run_route(c, router=fake_router); be = FakeBe()
    classify.run_classify(c, backends=be, sleep=lambda s: None)
    assert be.titles == 1 and be.models == 0         # title decided the page: no panel call
    assert read_jsonl(c.pages_jsonl)[0]["decided_by"] == "title_rule"


def test_seed_reuse_never_overwrites(tmp_path):
    c = setup(tmp_path, n=2); seed = tmp_path / "seed"; (seed / "panel").mkdir(parents=True)
    i1, i2 = SHA(1) + "_0000", SHA(2) + "_0000"
    c.seed_dir = str(seed); classify.run_route(c, router=fake_router)
    write_jsonl_atomic(str(seed / "titles.jsonl"), [{"id": i1, "form_code": "A", "printed_title": "SEEDED"}, {"id": SHA(9) + "_0000", "form_code": "A", "printed_title": "OTHER"}])
    write_jsonl_atomic(os.path.join(c.work, "titles.jsonl"), [{"id": i1, "form_code": "A", "printed_title": "MINE"}])
    write_jsonl_atomic(str(seed / "panel" / "cls_gflash.jsonl"), [{"id": i2, "form_code": KNOWN_FORM}])
    from classifier.pipeline import common as C
    n = classify.seed(c, C, C.Paths(c.work, "EHRC"))
    assert n["titles.jsonl"] == 0 and n[os.path.join("panel", "cls_gflash.jsonl")] == 1
    assert [r["printed_title"] for r in read_jsonl(os.path.join(c.work, "titles.jsonl"))] == ["MINE"]


# ---- student gate
def test_gate_thresholds_and_rare():
    fam = {"F1": "LAB", "F2": "NURSING", "RARE_X": "LAB"}
    preds = {"a": ("F1", 0.995), "b": ("F1", 0.99), "c": ("F2", 0.995), "d": ("RARE_X", 0.9999), "e": (None, 1.0)}
    g = StudentGate(lambda p: preds[p], {"default": 0.991, "family": {"NURSING": 0.999}}, fam)
    d = {k: g.decide(k)["decided"] for k in preds}
    assert d == {"a": True, "b": False, "c": False, "d": False, "e": False}
    assert StudentGate(lambda p: ("F1", 0.992)).decide("x")["decided"]       # default 0.991
    assert not StudentGate(lambda p: ("F1", 0.99)).decide("x")["decided"]


def test_load_thresholds(tmp_path):
    assert student_gate.load_thresholds(None) == {"default": 0.991, "family": {}}
    p = tmp_path / "t.json"; p.write_text(json.dumps({"family": {"LAB": 0.95}}))
    assert student_gate.load_thresholds(str(p)) == {"default": 0.991, "family": {"LAB": 0.95}}


def test_student_in_classify_only_tier2(tmp_path):
    c = setup(tmp_path, student=True); classify.run_route(c, router=fake_router)
    i1, i2, i3 = (SHA(k) + "_0000" for k in (1, 2, 3)); seed_titles(c, {i1: KNOWN_TITLE})
    code = next(f for f in TM.values() if f not in ("NOT_A_FORM_TITLE", KNOWN_FORM))
    calls = []; preds = {i2: (code, 0.999), i3: ("RARE_FOO", 0.9999)}
    def predict(path): calls.append(os.path.basename(path)); return preds[os.path.splitext(os.path.basename(path))[0]]
    classify.run_classify(c, predict=predict)
    pages = {r["id"]: r for r in read_jsonl(c.pages_jsonl)}
    assert pages[i1]["decided_by"] == "title_rule" and len(calls) == 2 and i1 + ".png" not in calls      # tier-1 page never goes to the student
    assert pages[i2]["decided_by"] == "student" and pages[i2]["form_code"] == code
    assert pages[i3]["decided_by"] == "pending_model"                                                    # RARE never decides
    assert {r["id"]: r["decided_by"] for r in read_jsonl(os.path.join(c.work, "final_labels.jsonl"))}[i2] == "student"
    assert i2 not in open(os.path.join(c.work, "tier2_ids.txt")).read()
    calls.clear(); classify.run_classify(c, predict=predict); assert calls == []                          # predictions cached on re-run


def test_novelty_report_no_spend(tmp_path):
    c = setup(tmp_path); classify.run_route(c, router=fake_router)
    t = "A BRAND NEW CONSENT FORM TITLE"; seed_titles(c, {SHA(1) + "_0000": t, SHA(2) + "_0000": t, SHA(3) + "_0000": KNOWN_TITLE})
    c.novelty_proposals = True                                  # requested, but max_usd == 0: no spend
    info = novelty_report.run(c, backends=Boom())
    rep = json.load(open(c.novelty_report))
    assert info["unknown_titles"] == 1 and rep["items"][0]["pages"] == 2 and rep["items"][0]["vendors"] == {"V1": 1, "V2": 1} and not rep["proposals_requested"]


def test_paid_classify_is_capped_by_ledger_rest_pending(tmp_path):
    from classifier.run import ledger as LG
    c = setup(tmp_path, n=3, max_usd=0.0041); classify.run_route(c, router=fake_router); be = FakeBe()
    info = classify.run_classify(c, backends=be, sleep=lambda s: None)
    assert be.titles == 2 and be.models == 0 and info["capped"] and info["spend"]["titles"]["capped"] and info["spend"]["titles"]["planned_calls"] == 3
    assert info["spend"]["titles"]["affordable_calls"] == 2
    led = LG.for_ctx(c); assert led.by_stage()["classify.titles"] == pytest.approx(0.004) and led.remaining() < LG.EST["title"]
    dec = sorted(r["decided_by"] for r in read_jsonl(c.pages_jsonl)); assert dec == ["pending_model", "title_rule", "title_rule"]
    classify.run_classify(c, backends=be, sleep=lambda s: None); assert be.titles == 2        # nothing affordable on rerun: no more calls


def test_paid_classify_charges_panel_estimates(tmp_path):
    from classifier.run import ledger as LG
    c = setup(tmp_path, n=1, max_usd=5.0); classify.run_route(c, router=fake_router)
    class NoTitle(FakeBe):
        def title_call(self, region, b): self.titles += 1; return json.dumps({"form_code": "BLANK", "printed_title": ""})
    be = NoTitle(); classify.run_classify(c, backends=be, sleep=lambda s: None)
    by = LG.for_ctx(c).by_stage()
    assert be.models >= 7 and by["classify.titles"] > 0 and by["classify.panel"] == pytest.approx(7 * LG.EST["panel_cheap_call"])
