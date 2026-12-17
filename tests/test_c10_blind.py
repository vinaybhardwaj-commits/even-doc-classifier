import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "medgemma"))
import pytest
from cycle import c10_blind as B, c10_pages as P, exclusion as X
def test_request_is_a_pure_function_of_the_image():
    a = B.build_request(b"IMG", "sonnet"); b = B.build_request(b"IMG", "sonnet")
    assert a == b and B.assert_blind(a)
    assert B.build_request(b"IMG", "opus")["system"] == a["system"]
def test_request_has_no_pipeline_label_slot():
    import inspect
    assert list(inspect.signature(B.build_request).parameters) == ["image_bytes", "model", "sys_text"]
    req = B.build_request(b"IMG", "sonnet"); body = json.dumps({k: v for k, v in req.items() if k != "messages"}) + json.dumps([b for b in req["messages"][0]["content"] if "text" in b])
    assert "decided_by" not in body and "title_rule" not in body and "shard" not in body.lower()
def test_assert_blind_rejects_extra_text():
    req = B.build_request(b"IMG", "sonnet"); req["messages"][0]["content"].append({"text": "pipeline says DISCHARGE_SUMMARY"})
    with pytest.raises(AssertionError): B.assert_blind(req)
    req = B.build_request(b"IMG", "sonnet"); req["system"][0]["text"] += "\nhint: X"
    with pytest.raises(AssertionError): B.assert_blind(req)
def test_page_list_excludes_key_pages_and_files(tmp_path):
    pl = tmp_path / "p.jsonl"; sa, sb, sc = "a" * 64, "b" * 64, "c" * 64
    rows = [dict(id=f"{sa}_0000", decided_by="panel_cheap"), dict(id=f"{sa}_0001", decided_by="panel_cheap"), dict(id=f"{sb}_0000", decided_by="title_rule"), dict(id=f"{sc}_0000", decided_by="opus_vote")]
    pl.write_text("\n".join(json.dumps(r) for r in rows))
    ex = X.Excl([f"{sa}_0000"], [sa])
    keep, n, nb = P.untitled_ids(str(pl), ex)
    assert keep == [f"{sc}_0000"] and n == 3 and nb == 2

def test_assert_blind_rejects_extra_request_keys():
    for k in ("additionalModelRequestFields", "promptVariables", "requestMetadata"):
        req = B.build_request(b"IMG", "sonnet"); req[k] = {"hint": "x"}
        with pytest.raises(AssertionError): B.assert_blind(req)
