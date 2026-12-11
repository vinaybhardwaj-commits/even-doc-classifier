"""Learnings log round trip with fakes."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from classifier.run import learning, catalogue_learn as CL, novelty_report, classify
from classifier.run.config import write_jsonl_atomic
from .test_classify import setup, fake_router, seed_titles, SHA
from .test_catalogue_learn import mkctx, FakeOpus, new_reply, imgs, NEW_T


def test_learnings_written_and_next_run_effect(tmp_path):
    c = mkctx(tmp_path / "a"); c.learnings_out = str(tmp_path / "repo_learning" / "EHRC.json")
    write_jsonl_atomic(c.identity_jsonl, [{"sha256": SHA(1), "hospital": "Apollo Hospitals"}, {"sha256": SHA(2), "hospital": "Apollo Hospitals"}, {"sha256": SHA(3), "hospital": "EHRC"}])
    write_jsonl_atomic(os.path.join(c.resolve_dir, "results.jsonl"), [{"read_uhid": "AH0000-000001", "registry_uhid": "AH2122-000361", "flags": ["uhid_misread_corrected"]}])
    os.makedirs(c.resolve_dir, exist_ok=True); json.dump({"mixed": [{"folder": "Patient Name 1"}]}, open(os.path.join(c.resolve_dir, "folder_flags.json"), "w"))
    novelty_report.run(c, client=FakeOpus(new_reply()), confirm=lambda *a: new_reply(), images=imgs)
    L = json.load(open(c.p("learning", "learnings.json")))
    assert L["schema_version"] == 1 and L["new_forms"][0]["form_code"] == "ZZ_NEW_FORM" and L["new_title_variants"][0]["hospital"] == "EHRC"
    assert L["misread_uhid_patterns"] == [{"read_shape": "AA9999-999999", "registry_shape": "AA9999-999999", "count": 1}]
    assert L["mixed_or_misfiled_folders"]["count"] == 1 and "Patient" not in json.dumps(L["mixed_or_misfiled_folders"])
    assert L["outside_institution_issuers"] == [{"name": "Apollo Hospitals", "count": 2}]
    assert os.path.exists(c.learnings_out)
    json.dump({**L, "known_letterheads": ["Some Letterhead Co"]}, open(c.learnings_out, "w"))
    # next run: fresh out dir, old repo catalogue (no catalogue_dir versions) but prior learnings -> variant applies, letterhead filtered
    c2 = mkctx(tmp_path / "b", titles={SHA(i) + "_0000": NEW_T for i in range(1, 4)} | {SHA(4) + "_0000": "SOME LETTERHEAD CO"}, usd=0.0)
    c2.learnings_in = c.learnings_out
    tm = CL.title_map(c2); assert tm[NEW_T] == "ZZ_NEW_FORM" and tm["SOME LETTERHEAD CO"] == "NOT_A_FORM_TITLE"
    info = novelty_report.run(c2)
    assert info["learn_groups"] == 0 and info["unknown_titles"] == 0
    c3 = mkctx(tmp_path / "c", usd=0.0); c3.learnings_in = str(tmp_path / "none.json")
    assert novelty_report.run(c3)["learn_groups"] == 1          # without the learnings the title is unknown
    classify.run_classify(c2)
    assert {r["form_code"] for r in CL.read_jsonl(c2.pages_jsonl) if r["id"] != SHA(4) + "_0000"} == {"ZZ_NEW_FORM"}
