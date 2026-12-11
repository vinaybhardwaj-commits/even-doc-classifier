import json, sys, types
import pytest
from helpers import *
from classifier.resolver import adjudicate_bedrock as AB, crosscheck_vertex as CV, calibrate as K, cli


class FakeBedrock:
    def __init__(self, reply='{"verdict":"same","candidate":"UHID-1","reason":"ok"}'): self.calls, self.reply = [], reply
    def converse(self, **kw):
        self.calls.append(kw); return {"output": {"message": {"content": [{"text": self.reply}]}}}


def test_bedrock_cost_rules():
    fb = FakeBedrock(); adj = AB.make_adjudicator(client=fb)
    adj({"names_read": ["A"]}, [{"uhid": "UHID-1"}]); adj({"names_read": ["B"]}, [{"uhid": "UHID-2"}] * 5)
    a, b = fb.calls
    assert json.dumps(a["system"], sort_keys=True).encode() == json.dumps(b["system"], sort_keys=True).encode()
    assert a["system"][0] == {"text": AB.SYSTEM_PROMPT} and a["system"][-1] == {"cachePoint": {"type": "default"}}
    assert "temperature" not in a["inferenceConfig"] and "temperature" not in b["inferenceConfig"]
    assert a["modelId"].startswith("global.anthropic.") and len(json.loads(b["messages"][0]["content"][0]["text"])["candidates"]) == 3
    assert "Ramesh" not in AB.SYSTEM_PROMPT


def test_bedrock_profile_passed_in(monkeypatch):
    seen = {}
    class Sess:
        def __init__(self, profile_name=None): seen["p"] = profile_name
        def client(self, svc, region_name=None): seen["svc"] = svc; return FakeBedrock()
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(Session=Sess))
    AB.make_adjudicator(); assert seen["p"] == "page-classifier" and seen["svc"] == "bedrock-runtime"
    AB.make_adjudicator(profile="other"); assert seen["p"] == "other"


@pytest.mark.parametrize("text,verdict", [('{"verdict":"same","candidate":"X","reason":"r"}', "same"), ("junk", "cannot_tell"),
                                          ('{"verdict":"maybe"}', "cannot_tell"), ('prefix {"verdict":"different","candidate":""} suffix', "different")])
def test_parse_reply(text, verdict): assert AB.parse_reply(text)["verdict"] == verdict


def test_vertex_confirmer_with_fake_client():
    class M:
        def generate_content(self, **kw): self.kw = kw; return types.SimpleNamespace(text='{"verdict":"same","candidate":"U","reason":""}')
    cl = types.SimpleNamespace(models=M())
    assert CV.make_confirmer(client=cl)({"a": 1}, [{"uhid": "U"}])["verdict"] == "same"


def test_calibrate_precision_recall_and_suggestion():
    recs, labels = [], {}
    def rec(i, rung, status, uhid, score, margin, top):
        recs.append({"file": f"f{i}", "rung": rung, "status": status, "patient_uhid": uhid,
                     "rung_verdicts": {"R2": {"score": score, "margin": margin, "top_uhid": top, "anchor": True, "name_ok": True, "reason": ""}}})
    for i in range(40): rec(i, "R2", "linked", "U1", 20, 10, "U1"); labels[f"f{i}"] = "U1"
    for i in range(40, 45): rec(i, "R2", "linked", "U1", 15, 7, "U1"); labels[f"f{i}"] = "U1"
    rec(45, "R2", "linked", "U9", 14.5, 6.5, "U9"); labels["f45"] = "U1"                     # wrong low-score link
    rec(46, "R6", "unresolved", None, 3, 1, "U1"); labels["f46"] = "different"
    st = K.per_rung(recs, labels)["R2"]
    assert st["linked"] == 46 and st["correct"] == 45 and st["precision"] == round(45 / 46, 4)
    best = K.suggest(recs, labels, 0.995)
    assert best["precision"] >= 0.995 and (best["T_link"], best["T_margin"], best["linked"]) == (15, 7, 45)
    assert K.suggest(recs, {f"f{i}": "nope" for i in range(47)}, 0.995) is None


def test_cli_run_end_to_end(tmp_path):
    import csv
    reg_p, vis_p = tmp_path / "reg.csv", tmp_path / "visits.csv"
    for p, rows in ((reg_p, registry_rows()), (vis_p, visit_rows())):
        with open(p, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    files = [{"file": "a.pdf", "sha256": "h1", "batch": "B1"}, {"file": "b.pdf", "sha256": "h2", "batch": "B1"}, {"file": "c.pdf", "sha256": "missing", "batch": "B1"}]
    (tmp_path / "files.jsonl").write_text("\n".join(map(json.dumps, files)))
    (tmp_path / "id.jsonl").write_text("\n".join(json.dumps(r) for r in [idrow(sha="h1"), idrow(sha="h2", name="Nobody")]))
    out = tmp_path / "out.jsonl"
    assert cli.main(["run", "--files", str(tmp_path / "files.jsonl"), "--identity", str(tmp_path / "id.jsonl"), "--registry", str(reg_p), "--visits", str(vis_p), "--out", str(out)]) == 0
    recs = {j["file"]: j for j in map(json.loads, out.read_text().splitlines())}
    assert recs["a.pdf"]["status"] == "linked" and recs["b.pdf"]["status"] == "unresolved" and recs["c.pdf"]["status"] == "unresolved"
    assert json.loads(open(str(out) + ".scorecard.json").read())["B1"]["files"] == 3
    lab = tmp_path / "lab.jsonl"; lab.write_text(json.dumps({"file": "a.pdf", "label": "UHID-100001"}))
    assert cli.main(["calibrate", "--results", str(out), "--labels", str(lab)]) == 0


def test_registry_requires_individual_id():
    from classifier.resolver.registry import Registry
    with pytest.raises(ValueError): Registry([{"kx_uhid": "UHID-1", "name": "X"}])
