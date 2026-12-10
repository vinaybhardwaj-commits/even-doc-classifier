import re, pytest
from common.store import MemoryStore
from upload import batches as B
from upload.auth import Allowlist, Auth
from intake.parse import parse_json_reply, parse_extract, parse_classify, clean_uhid, clean_date
from intake.filing import build_record, consensus
from intake.vendor import classifier_v3 as V3
from tests.conftest import allow, H
from fastapi import HTTPException


class Req:
    def __init__(self, h): self.headers = h


def test_batch_id_format():
    assert re.match(r"^B\d{8}-[A-Z2-7]{6}$", B.new_batch_id())
    assert len({B.new_batch_id() for _ in range(50)}) == 50


def test_auth_verifier_allowlist_and_ttl():
    s = MemoryStore(); allow(s, [{"email": "A@x.test", "role": "scanner"}])
    now = [0.0]; al = Allowlist(s, ttl=60, clock=lambda: now[0])
    a = Auth(al, lambda t: {"good": "a@x.test", "stranger": "z@x.test"}[t])
    assert a.user(Req({"authorization": "Bearer good"}))["role"] == "scanner"
    with pytest.raises(HTTPException) as e: a.user(Req({"authorization": "Bearer stranger"}))
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e: a.user(Req({"authorization": "Bearer bogus"}))
    assert e.value.status_code == 401
    with pytest.raises(HTTPException) as e: a.user(Req({}))
    assert e.value.status_code == 401
    allow(s, [{"email": "z@x.test", "role": "admin"}])
    with pytest.raises(HTTPException): a.user(Req({"authorization": "Bearer stranger"}))   # cached
    now[0] = 61
    assert a.user(Req({"authorization": "Bearer stranger"}))["role"] == "admin"


def test_dev_trust_only_when_enabled():
    s = MemoryStore(); allow(s, [{"email": "a@x.test", "role": "scanner"}])
    off = Auth(Allowlist(s), lambda t: (_ for _ in ()).throw(ValueError()), dev_trust=False)
    with pytest.raises(HTTPException) as e: off.user(Req({"x-dev-email": "a@x.test"}))
    assert e.value.status_code == 401
    assert Auth(Allowlist(s), None, dev_trust=True).user(Req({"x-dev-email": "a@x.test"}))["email"] == "a@x.test"


def test_type_and_size_rejection():
    s = MemoryStore(); u = {"email": "a@x.test", "site": "EHRC"}
    m = B.create_batch(s, u)
    ok = {"sha256": "a" * 64, "name": "s.pdf", "bytes": 10, "content_type": "application/pdf"}
    assert B.register_file(s, m["batch_id"], ok, "http://o")["duplicate"] is False
    for bad in ({**ok, "sha256": "b" * 64, "name": "s.exe", "content_type": "application/x-msdownload"},
                {**ok, "sha256": "c" * 64, "bytes": B.MAX_BYTES + 1}, {**ok, "sha256": "d" * 64, "bytes": 0}, {**ok, "sha256": "short"}):
        with pytest.raises(B.Reject): B.register_file(s, m["batch_id"], bad, "http://o")
    assert B.register_file(s, m["batch_id"], {**ok, "sha256": "e" * 64, "name": "x.TIFF", "content_type": ""}, "http://o")["object"].endswith(".tif")


def test_duplicate_detection_inbox_mirror_and_same_batch():
    s = MemoryStore(); u = {"email": "a@x.test", "site": "EHRC"}
    m = B.create_batch(s, u); bid = m["batch_id"]
    f = lambda c: {"sha256": c * 64, "name": "s.pdf", "bytes": 5, "content_type": "application/pdf"}
    s.put_bytes(f"inbox/objects/{'1'*64}.pdf", b"12345")
    s.other(B.MIRROR_BUCKET).put_bytes(f"objects/{'2'*64}.pdf", b"12345")
    assert B.register_file(s, bid, f("1"), "o")["duplicate"]
    assert B.register_file(s, bid, f("2"), "o")["duplicate"]
    r = B.register_file(s, bid, f("3"), "o"); assert not r["duplicate"]
    assert B.register_file(s, bid, f("3"), "o")["duplicate"]           # same file twice in one batch
    st = {x["sha256"][0]: x["status"] for x in s.get_json(B.mkey(bid))["files"]}
    assert st == {"1": "duplicate", "2": "duplicate", "3": "uploading"}


def test_manifest_done_and_close():
    s = MemoryStore(); m = B.create_batch(s, {"email": "a@x.test", "site": "EHRC"}); bid = m["batch_id"]
    sha = H(b"hello")
    B.register_file(s, bid, {"sha256": sha, "name": "s.pdf", "bytes": 5, "content_type": "application/pdf"}, "o")
    with pytest.raises(B.Reject): B.file_done(s, bid, sha)             # nothing uploaded yet
    s.put_bytes(f"inbox/objects/{sha}.pdf", b"hello!")
    with pytest.raises(B.Reject): B.file_done(s, bid, sha)             # wrong size
    s.put_bytes(f"inbox/objects/{sha}.pdf", b"hello")
    assert B.file_done(s, bid, sha)["status"] == "received"
    assert s.exists(f"work/queue/{bid}/{sha}.json")
    f = s.get_json(B.mkey(bid))["files"][0]; assert f["status"] == "received" and f["md5"]
    assert B.close_batch(s, bid)["closed_at"]
    with pytest.raises(B.Reject): B.register_file(s, bid, {"sha256": "f" * 64, "name": "s.pdf", "bytes": 5, "content_type": "application/pdf"}, "o")


def test_parse_tolerates_chatter():
    assert parse_json_reply('Sure! Here you go:\n```json\n{"form_code": "FACESHEET", "x": {"y": 1}}\n```\nHope that helps {') == {"form_code": "FACESHEET", "x": {"y": 1}}
    assert parse_json_reply("no json here") is None and parse_json_reply("") is None
    e = parse_extract('Result: {"uhid": "UHID 00-000000", "ip_number": "IP/1", "admission_date": "05/12/2026", "discharge_date": "", "printed_title": " Face  Sheet ", "is_blank": "false"}')
    assert e["uhid"] == "00000000" and e["admission_date"] == "2026-12-05" and e["discharge_date"] is None and not e["is_blank"]
    assert parse_extract("garbage")["parsed"] is False
    assert clean_uhid("12") is None and clean_date("2026-13-40") is None
    assert parse_classify('{"form_code": "NOPE"}', {"FACESHEET"})["form_code"] is None
    assert parse_classify('ok {"form_code": "FACESHEET"}', {"FACESHEET"})["form_code"] == "FACESHEET"


def test_consensus_and_filing_record():
    assert consensus(["1", "1", "2"]) == ("1", True) and consensus([None, None]) == (None, False) and consensus(["7"]) == ("7", False)
    cat = V3.load_catalogue(); pg = lambda **k: {"form_code": "FACESHEET", "decided_by": "title_rule", "uhid": "00000000", **k}
    r = build_record("B1", "op", "EHRC", "ab" * 32, 1, 3, [pg(), pg(), pg(uhid="00000001")], cat, "t")
    assert r["uhid"] == "00000000" and "uhid_conflict" in r["flags"] and r["lexicon_class"] == cat["FACESHEET"]["pulse_class"]
    assert r["doc_id"] == "ab" * 32 + "_p001-003" and r["decided_by"] == "title_rule"
    r = build_record("B1", "op", "EHRC", "ab" * 32, 1, 2, [pg(uhid=None), pg(uhid=None, form_code="BLANK_OR_STRUCK_THROUGH", decided_by="gemini_only")], cat, "t")
    assert set(r["flags"]) == {"no_uhid", "blank_pages"} and r["decided_by"] == "mixed" and r["uhid"] is None


def test_title_rule_vendor():
    cat = V3.load_catalogue(); t = V3.title_map(cat)
    assert V3.title_rule("  not a title at all ", t) is None
    some = next(v for r in cat.values() if r["form_code"] == "FACESHEET" for v in r["title_variants"].split(" | ") if v.strip())
    assert V3.title_rule(some.lower(), t) == "FACESHEET"
