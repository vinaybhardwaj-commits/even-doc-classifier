"""Refuter (Opus) adversarial tests for intake-v131-build (60500e7). Synthetic data only; strict xfail = open finding."""
import json, os, subprocess
import pytest
from intake.pipeline import run_batch
from intake.vendor import classifier_v3 as V3
from tests.mrd.conftest import make_pdf, StubReader
from tests.mrd.test_integration import ingest, SC

CLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # this repo: vendored files come from its own history


def ex(t, **k):
    return json.dumps({"uhid": "UHID-000000", "printed_title": t, **k})


def _rows(store, bid, name):
    return [json.loads(l) for l in store.get_bytes(f"work/intake/{bid}/{name}").decode().splitlines() if l.strip()]


# ---- vendoring fidelity -------------------------------------------------------------------------------
@pytest.mark.skipif(subprocess.run(["git", "-C", CLS, "cat-file", "-e", open(os.path.join(os.path.dirname(V3.__file__), "COMMIT")).read().strip() + "^{commit}"], capture_output=True).returncode != 0,
                    reason="vendored commit not in this checkout (shallow clone)")
@pytest.mark.parametrize("src,dst", [("taxonomy/form_catalogue.csv", "form_catalogue.csv"), ("classifier/title_map.py", "title_map.py")])
def test_vendored_files_byte_identical_to_recorded_commit(src, dst):
    commit = open(os.path.join(V3.HERE, "COMMIT")).read().strip()
    up = subprocess.run(["git", "-C", CLS, "show", f"{commit}:{src}"], capture_output=True, check=True).stdout
    assert open(os.path.join(V3.HERE, dst), "rb").read() == up


def test_vendor_title_map_and_intake_title_map_agree():
    from intake.vendor import title_map as TM
    rows = list(V3.load_catalogue().values())
    assert TM.load_title_map(rows=rows) == V3.title_map()


def test_vendored_load_title_map_default_path_works():
    from intake.vendor import title_map as TM
    assert len(TM.load_title_map()) == len(V3.title_map())


# ---- title rule: v1.3.1 behaviour ---------------------------------------------------------------------
@pytest.mark.parametrize("t", ["Consent", "consent form", "CONSENT\tFORM", "  Consent  "])
def test_bare_consent_never_decides_any_spacing(t):
    assert V3.title_rule(t, V3.title_map()) is None


def test_eight_consent_is_hospitalisation_packet():
    assert V3.title_rule("8. Consent", V3.title_map()) == "CONSENT_HOSPITALIZATION"


def test_every_non_form_target_in_live_catalogue_is_ignored():
    t = V3.title_map()
    hits = [k for k, v in t.items() if v in V3.NOT_A_FORM]
    assert hits and all(V3.title_rule(k, t) is None for k in hits)
    assert all(not V3.is_unknown_title(k, t) for k in hits)


def test_title_listed_as_both_non_form_and_form_does_not_decide():
    import collections
    seen = collections.defaultdict(set)
    for r in V3.load_catalogue().values():
        for v in r["title_variants"].split(" | "):
            if v.strip():
                seen[V3.norm(v)].add(r["form_code"])
    amb = [k for k, v in seen.items() if len(v) > 1]
    assert amb
    t = V3.title_map()
    assert all(V3.title_rule(k, t) is None for k in amb)


def test_gemini_cannot_return_not_a_form_title():
    from intake.parse import parse_classify
    _, codes = V3.catalogue_prompt()
    assert "NOT_A_FORM_TITLE" not in codes
    assert parse_classify('{"form_code": "NOT_A_FORM_TITLE"}', codes)["form_code"] is None


# ---- unknown_title per batch --------------------------------------------------------------------------
def test_unknown_title_makes_no_model_call_when_title_rule_decides(store):
    from upload import batches as B
    bid = B.create_batch(store, {"email": SC, "site": "EHRC"})["batch_id"]
    ingest(store, bid, make_pdf(1, "k"))
    known = V3.load_catalogue()["FACESHEET"]["title_variants"].split(" | ")[0]
    r = StubReader([ex(known)], [])                       # any classify call would IndexError -> classify_failed
    s = run_batch(store, bid, r, workers=1)
    p = _rows(store, bid, "pages.jsonl")[0]
    assert p["decided_by"] == "title_rule" and p["error"] is None and s["unknown_titles"] == 0


def test_unknown_title_rows_survive_only_sha_rerun_of_other_file(store):
    from upload import batches as B
    bid = B.create_batch(store, {"email": SC, "site": "EHRC"})["batch_id"]
    a = ingest(store, bid, make_pdf(1, "a"))
    b = ingest(store, bid, make_pdf(1, "b"))
    fs = '{"form_code": "FACESHEET"}'
    run_batch(store, bid, StubReader([ex("Gap A"), ex("Gap B")], [fs, fs]), workers=1)
    s = run_batch(store, bid, StubReader([ex("Gap B2")], [fs]), workers=1, only_sha=b)
    rows = _rows(store, bid, "unknown_titles.jsonl")
    assert [(r["sha256"], r["unknown_title"]) for r in rows] == [(a, "Gap A"), (b, "Gap B2")]
    assert s["unknown_titles"] == 2


def test_unknown_title_rerun_clears_gap_once_catalogued(store):
    from upload import batches as B
    bid = B.create_batch(store, {"email": SC, "site": "EHRC"})["batch_id"]
    a = ingest(store, bid, make_pdf(1, "c"))
    run_batch(store, bid, StubReader([ex("Gap A")], ['{"form_code": "FACESHEET"}']), workers=1)
    known = V3.load_catalogue()["FACESHEET"]["title_variants"].split(" | ")[0]
    s = run_batch(store, bid, StubReader([ex(known)], []), workers=1, only_sha=a)
    assert _rows(store, bid, "unknown_titles.jsonl") == [] and s["unknown_titles"] == 0


def test_extract_failure_is_not_an_unknown_title(store):
    from upload import batches as B
    bid = B.create_batch(store, {"email": SC, "site": "EHRC"})["batch_id"]
    ingest(store, bid, make_pdf(1, "f"))

    class Boom(StubReader):
        def extract(self, j): raise RuntimeError("x")
    s = run_batch(store, bid, Boom([], ['{"form_code": "FACESHEET"}']), workers=1)
    assert s["unknown_titles"] == 0


def test_unknown_title_from_classify_fallback_recorded(store):
    from upload import batches as B
    bid = B.create_batch(store, {"email": SC, "site": "EHRC"})["batch_id"]
    ingest(store, bid, make_pdf(1, "g"))
    s = run_batch(store, bid, StubReader([ex("")], ['{"form_code": "FACESHEET", "printed_title": "Brand New Gap"}']), workers=1)
    assert s["unknown_titles"] == 1


# ---- Bedrock cost rule --------------------------------------------------------------------------------
class _RT:
    def __init__(self): self.calls = []
    def converse(self, **k):
        self.calls.append(k)
        return {"output": {"message": {"content": [{"text": '{"form_code": "FACESHEET"}'}]}}}


def _capture(monkeypatch):
    import intake.bedrock_pass as BP
    rt = _RT()

    class S:
        def client(self, *a, **k): return rt
    monkeypatch.setattr(BP, "_session", lambda: S())
    return BP, rt


def test_bedrock_no_temperature_and_system_byte_identical(monkeypatch):
    BP, rt = _capture(monkeypatch)
    for m in (BP.SONNET, BP.OPUS):
        call = BP._caller(m, V3.catalogue_prompt()[0])
        call(b"a"); call(b"b")
    assert all("temperature" not in c["inferenceConfig"] and c["inferenceConfig"]["maxTokens"] == 600 for c in rt.calls)
    assert json.dumps(rt.calls[0]["system"]) == json.dumps(rt.calls[1]["system"]) == json.dumps(rt.calls[2]["system"])
    assert V3.catalogue_prompt()[0] == V3.catalogue_prompt()[0]


def test_bedrock_anthropic_system_ends_with_cache_point(monkeypatch):
    BP, rt = _capture(monkeypatch)
    BP._caller(BP.SONNET, V3.catalogue_prompt()[0])(b"a")
    assert rt.calls[0]["system"][-1] == {"cachePoint": {"type": "default"}}
