"""Catalogue learning with fakes: no network, no models, repo taxonomy untouched."""
import csv, hashlib, json, os, sys
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import catalogue_learn as CL, classify, novelty_report
from classifier.run.config import read_jsonl
from .test_classify import setup, fake_router, seed_titles, SHA, KNOWN_TITLE, KNOWN_FORM

NEW_T = "ZZ BRAND NEW CONSENT FORM TITLE"
REPO_CSV = CL.BASE_CSV


class FakeOpus:
    def __init__(self, reply): self.reply, self.calls = reply, 0
    def converse(self, **kw):
        self.calls += 1
        return {"output": {"message": {"content": [{"text": json.dumps(self.reply)}]}}, "usage": {"inputTokens": 1000, "outputTokens": 100}}


def new_reply(code="ZZ_NEW_FORM", title="ZZ New Form"):
    return {"decision": "new", "existing_code": "", "reason": "r", "new": {"code": code, "title": title, "family": "OTHER", "l1_class": "PATIENT_CHART", "pulse_class": "PATIENT_CHART", "title_variants": [NEW_T], "untitled_look": "x"}}


def mkctx(tmp, n=4, titles=None, usd=5.0):
    os.makedirs(tmp, exist_ok=True); c = setup(tmp, n=n); c.max_usd = usd; c.novelty_proposals = True; c.catalogue_dir = str(tmp / "cat")
    classify.run_route(c, router=fake_router)
    seed_titles(c, titles or {SHA(i) + "_0000": NEW_T for i in range(1, n + 1)})
    return c


def sha_file(p): return hashlib.sha256(open(p, "rb").read()).hexdigest()
def imgs(ids): return [(b"x", "jpeg")] * len(ids)


def test_agreement_writes_v14_with_hospital_and_changelog(tmp_path):
    before = sha_file(REPO_CSV); c = mkctx(tmp_path)
    info = novelty_report.run(c, client=FakeOpus(new_reply()), confirm=lambda *a: new_reply("zz-new form", "other name"), images=imgs)
    assert info["new_version"] == "v1.4" and info["unresolved"] == 0
    v = os.path.join(c.catalogue_dir, "form_catalogue_v1.4.csv"); rows = list(csv.DictReader(open(v)))
    new = [r for r in rows if r["form_code"] == "ZZ_NEW_FORM"][0]
    assert new["hospitals"] == "EHRC" and NEW_T in new["title_variants"]
    assert all(r["hospitals"] == "" for r in rows if r["form_code"] != "ZZ_NEW_FORM")
    log = open(os.path.join(c.catalogue_dir, "CHANGELOG.md")).read(); assert "v1.4" in log and "EHRC" in log and "ZZ_NEW_FORM" in log
    assert sha_file(REPO_CSV) == before and not os.path.exists(os.path.join(CL.REPO_VERSIONS, "form_catalogue_v1.4.csv"))
    assert CL.active(c)[1] == "v1.4"
    rep = json.load(open(c.novelty_report))["catalogue"]; assert rep["new_forms"] == ["ZZ_NEW_FORM"] and rep["unresolved_proposals"] == 0
    # hospital scoping: another hospital does not see the new variant
    import title_map
    assert title_map.load_title_map(v, hospital="EHBR").get(title_map.norm(NEW_T)) is None
    assert title_map.load_title_map(v, hospital="EHRC")[title_map.norm(NEW_T)] == "ZZ_NEW_FORM"


def test_existing_variant_overlay_and_next_version_keeps_old(tmp_path):
    c = mkctx(tmp_path); rep = {"decision": "existing", "existing_code": KNOWN_FORM, "reason": "r", "new": None}
    novelty_report.run(c, client=FakeOpus(rep), confirm=lambda *a: rep, images=imgs)
    v14 = os.path.join(c.catalogue_dir, "form_catalogue_v1.4.csv"); h14 = sha_file(v14)
    r = [x for x in csv.DictReader(open(v14)) if x["hospitals"] == "EHRC"]; assert r[0]["form_code"] == KNOWN_FORM and r[0]["title_variants"] == NEW_T
    # second batch with another title: new file v1.5, v1.4 byte-identical
    c2 = mkctx(tmp_path / "b", titles={SHA(i) + "_0000": "YY ANOTHER NEW TITLE HERE" for i in range(1, 5)}); c2.catalogue_dir = c.catalogue_dir
    novelty_report.run(c2, client=FakeOpus(new_reply("YY_FORM")), confirm=lambda *a: new_reply("YY_FORM"), images=imgs)
    assert os.path.exists(os.path.join(c.catalogue_dir, "form_catalogue_v1.5.csv")) and sha_file(v14) == h14


def test_disagreement_is_unresolved(tmp_path):
    before = sha_file(REPO_CSV); c = mkctx(tmp_path)
    info = novelty_report.run(c, client=FakeOpus(new_reply("AAA_FORM")), confirm=lambda *a: new_reply("BBB_FORM", "different"), images=imgs)
    assert info["new_version"] is None and info["unresolved"] == 1 and not CL.versions(c.catalogue_dir)
    u = json.load(open(c.p("novelty", "unresolved.json"))); assert u[0]["reason"] == "disagree" and u[0]["title"] == NEW_T and u[0]["hospital"] == "EHRC"
    assert json.load(open(c.novelty_report))["catalogue"]["unresolved_proposals"] == 1 and sha_file(REPO_CSV) == before


def test_threshold_three_pages(tmp_path):
    c = mkctx(tmp_path, n=2); op = FakeOpus(new_reply())
    info = novelty_report.run(c, client=op, confirm=lambda *a: new_reply(), images=imgs)
    assert info["learn_groups"] == 0 and op.calls == 0 and info["new_version"] is None


def test_no_spend_no_network(tmp_path):
    c = mkctx(tmp_path, usd=0.0)
    class Boom:
        def proposal_client(self): raise AssertionError("network")
    info = novelty_report.run(c, backends=Boom(), confirm=lambda *a: 1 / 0)
    assert info["new_version"] is None and info["learn_groups"] == 1 and info["unresolved"] == 0


def test_cap_stops_proposals(tmp_path):
    titles = {}
    for i, t in enumerate(["AA FIRST NEW TITLE", "BB SECOND NEW TITLE"]):
        for k in range(3): titles[SHA(i * 3 + k + 1) + "_0000"] = t
    c = mkctx(tmp_path / "x", n=6, titles=titles, usd=0.0001); op = FakeOpus(new_reply())
    novelty_report.run(c, client=op, confirm=lambda *a: new_reply(), images=imgs)
    assert op.calls == 1 and [u["reason"] for u in json.load(open(c.p("novelty", "unresolved.json")))] == ["cap_reached"] * 2


def test_reclassify_only_pending_or_panel(tmp_path):
    c = mkctx(tmp_path)
    rows = [{"id": SHA(1) + "_0000", "decided_by": "pending_model", "form_code": None}, {"id": SHA(2) + "_0000", "decided_by": "opus_vote", "form_code": "OTHER_X"},
            {"id": SHA(3) + "_0000", "decided_by": "title_rule", "form_code": "KEEP"}, {"id": SHA(4) + "_0000", "decided_by": "student", "form_code": "KEEP2"}]
    from classifier.run.config import write_jsonl_atomic
    write_jsonl_atomic(c.pages_jsonl, rows)
    novelty_report.run(c, client=FakeOpus(new_reply()), confirm=lambda *a: new_reply(), images=imgs)
    out = {r["id"]: r for r in read_jsonl(c.pages_jsonl)}
    assert [out[SHA(i) + "_0000"]["form_code"] for i in (1, 2, 3, 4)] == ["ZZ_NEW_FORM", "ZZ_NEW_FORM", "KEEP", "KEEP2"]
    assert [out[SHA(i) + "_0000"]["decided_by"] for i in (1, 2, 3, 4)] == ["title_rule", "title_rule", "title_rule", "student"]
    assert all(r["catalogue_version"] == "v1.4" for r in out.values())


def test_classify_uses_latest_version(tmp_path):
    c = mkctx(tmp_path, usd=0.0)
    novelty_report.run(c, client=None)   # nothing
    c.max_usd = 1.0
    novelty_report.run(c, client=FakeOpus(new_reply()), confirm=lambda *a: new_reply(), images=imgs)
    c.max_usd = 0.0
    info = classify.run_classify(c)
    assert info["catalogue_version"] == "v1.4"
    rows = read_jsonl(c.pages_jsonl); assert {r["catalogue_version"] for r in rows} == {"v1.4"} and {r["form_code"] for r in rows} == {"ZZ_NEW_FORM"}


def test_default_catalogue_dir_is_under_out_and_promote_is_explicit(tmp_path):
    c = mkctx(tmp_path); del c.catalogue_dir
    assert CL.catalogue_dir(c) == c.p("catalogue")
    novelty_report.run(c, client=FakeOpus(new_reply()), confirm=lambda *a: new_reply(), images=imgs)
    assert os.path.exists(os.path.join(c.out, "catalogue", "form_catalogue_v1.4.csv")) and not os.path.exists(os.path.join(CL.REPO_VERSIONS, "form_catalogue_v1.4.csv"))
    dest = str(tmp_path / "promoted")
    assert CL.promote(c, dest) == ["form_catalogue_v1.4.csv"] and os.path.exists(os.path.join(dest, "CHANGELOG.md"))
    assert CL.promote(c, dest) == []                                              # idempotent
    open(os.path.join(dest, "form_catalogue_v1.4.csv"), "a").write("x")
    with pytest.raises(SystemExit): CL.promote(c, dest)                          # never overwrites a different version


def test_no_confirmer_means_no_opus_call_and_one_record(tmp_path):
    c = mkctx(tmp_path); opus = FakeOpus(new_reply()); c.novelty_confirm = None
    info = novelty_report.run(c, client=opus, images=imgs)
    assert opus.calls == 0 and info["unresolved"] == 1 and info["usd"] == 0
    u = json.load(open(os.path.join(c.out, "novelty", "unresolved.json"))); assert [x["reason"] for x in u] == ["no_confirmer"]


def test_rerun_reclassifies_stale_pages_even_without_groups_and_is_idempotent(tmp_path):
    from classifier.run.config import write_jsonl_atomic
    c = mkctx(tmp_path)
    write_jsonl_atomic(c.pages_jsonl, [{"id": SHA(i) + "_0000", "sha256": SHA(i), "page": 0, "decided_by": "pending_model", "form_code": None} for i in range(1, 5)])
    novelty_report.run(c, client=FakeOpus(new_reply()), confirm=lambda *a: new_reply(), images=imgs)
    rows = read_jsonl(c.pages_jsonl)
    for r in rows: r.update(form_code=None, decided_by="pending_model", catalogue_version="v1.3")      # as if the process died before the reclassify wrote
    write_jsonl_atomic(c.pages_jsonl, rows)
    opus = FakeOpus(new_reply()); info = novelty_report.run(c, client=opus, confirm=lambda *a: new_reply(), images=imgs)
    assert opus.calls == 0 and info["new_version"] is None
    assert {r["form_code"] for r in read_jsonl(c.pages_jsonl)} == {"ZZ_NEW_FORM"} and {r["catalogue_version"] for r in read_jsonl(c.pages_jsonl)} == {"v1.4"}
    before = open(c.pages_jsonl).read(); novelty_report.run(c, client=opus, confirm=lambda *a: new_reply(), images=imgs); assert open(c.pages_jsonl).read() == before


def test_novelty_spend_goes_to_the_run_ledger(tmp_path):
    from classifier.run import ledger as LG
    c = mkctx(tmp_path); novelty_report.run(c, client=FakeOpus(new_reply()), confirm=lambda *a: (new_reply(), 0.5), images=imgs)
    assert LG.for_ctx(c).by_stage()["novelty"] >= 0.5


def test_gemini_confirmer_uses_injected_client_and_estimates_cost(tmp_path):
    seen = {}
    class Types:
        class Part:
            @staticmethod
            def from_bytes(data, mime_type): return ("part", mime_type)
        class GenerateContentConfig:
            def __init__(self, **k): seen["cfg"] = k
    class Models:
        def generate_content(self, model, contents, config): seen["n"] = len(contents); return type("R", (), {"text": json.dumps(new_reply())})()
    conf = CL.make_gemini_confirmer(client_factory=lambda: (type("C", (), {"models": Models()})(), Types))
    rows = CL._rows(CL.BASE_CSV)[0]; d, usd = conf("T", [(b"x", "jpeg")] * 2, {"A": 1}, rows)
    assert d["decision"] == "new" and usd > 0 and seen["n"] == 3 and seen["cfg"]["temperature"] == 0
