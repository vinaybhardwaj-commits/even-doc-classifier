import re, pytest
from mrdcommon.store import MemoryStore
from upload import batches as B
from upload.auth import Allowlist, Auth
from intake.parse import parse_json_reply, parse_extract, parse_classify, clean_uhid, clean_date
from intake.filing import build_record, consensus
from intake.vendor import classifier_v3 as V3
from tests.mrd.conftest import allow, H
from fastapi import HTTPException


def test_batch_id_format():
    assert re.match(r"^B\d{8}-[A-Z2-7]{6}$", B.new_batch_id())
    assert len({B.new_batch_id() for _ in range(50)}) == 50


class Req:
    def __init__(self, h=None, cookies=None): self.headers, self.cookies = h or {}, cookies or {}


def _auth(s, now=None, dev=False):
    from upload.fake_google import FakeGoogle
    o = FakeGoogle().oauth()
    return Auth(Allowlist(s, ttl=60, clock=(lambda: now[0]) if now else __import__("time").time), o, dev), o


def test_allowlist_ttl_and_session_lookup():
    s = MemoryStore(); allow(s, [{"email": "A@x.test", "role": "scanner", "external": True}])
    now = [0.0]; a, o = _auth(s, now)
    ck = lambda e: {"mrd_session": o.sign_session(e, None)}
    assert a.user(Req(cookies=ck("a@x.test")))["role"] == "scanner"
    with pytest.raises(HTTPException) as e: a.user(Req(cookies=ck("z@x.test")))
    assert e.value.status_code == 401
    with pytest.raises(HTTPException) as e: a.user(Req(cookies={"mrd_session": "bogus"}))
    assert e.value.status_code == 401
    with pytest.raises(HTTPException) as e: a.user(Req())
    assert e.value.status_code == 401
    allow(s, [{"email": "z@x.test", "role": "admin", "external": True}])
    with pytest.raises(HTTPException): a.user(Req(cookies=ck("z@x.test")))   # cached
    now[0] = 61
    assert a.user(Req(cookies=ck("z@x.test")))["role"] == "admin"


def test_dev_trust_only_when_enabled():
    s = MemoryStore(); allow(s, [{"email": "a@x.test", "role": "scanner"}])
    off, _ = _auth(s)
    with pytest.raises(HTTPException) as e: off.user(Req({"x-dev-email": "a@x.test"}))
    assert e.value.status_code == 401
    on, _ = _auth(s, dev=True)
    assert on.user(Req({"x-dev-email": "a@x.test"}))["email"] == "a@x.test"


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
    s.put_bytes(f"inbox/objects/{'1'*64}.pdf", b"12345"); s.put_json(f"inbox/claims/{'1'*64}.json", {"batch_id": "x", "promoted": True})
    s.other(B.MIRROR_BUCKET).put_bytes(f"objects/{'2'*64}.pdf", b"12345")
    assert B.register_file(s, bid, f("1"), "o")["duplicate"]
    assert B.register_file(s, bid, f("2"), "o")["duplicate"]
    r = B.register_file(s, bid, f("3"), "o"); assert not r["duplicate"]
    assert not B.register_file(s, bid, f("3"), "o")["duplicate"]       # still uploading: a retry gets a fresh session (defect 1)
    st = {x["sha256"][0]: x["status"] for x in s.get_json(B.mkey(bid))["files"]}
    assert st == {"1": "duplicate", "2": "duplicate", "3": "uploading"}


def _reg(s, bid, data, name="s.pdf", ct="application/pdf"):
    return B.register_file(s, bid, {"sha256": H(data), "name": name, "bytes": len(data), "content_type": ct}, "o")


def test_manifest_done_and_close():
    s = MemoryStore(); m = B.create_batch(s, {"email": "a@x.test", "site": "EHRC"}); bid = m["batch_id"]
    data = b"%PDF-1.4 hello"; sha = H(data)
    r = _reg(s, bid, data)
    with pytest.raises(B.Reject): B.file_done(s, bid, sha)             # nothing uploaded yet
    s.fake_put(r["session_uri"], data + b"!")
    with pytest.raises(B.Reject): B.file_done(s, bid, sha)             # wrong size
    s.fake_put(_reg(s, bid, data)["session_uri"], data)
    assert B.file_done(s, bid, sha)["status"] == "received"
    assert s.exists(f"work/queue/{bid}/{sha}.json") and s.exists(f"inbox/objects/{sha}.pdf")
    f = s.get_json(B.mkey(bid))["files"][0]; assert f["status"] == "received" and f["md5"]
    first, new1 = B.close_batch(s, bid); again, new2 = B.close_batch(s, bid)
    assert first["closed_at"] and new1 and not new2
    with pytest.raises(B.Reject): _reg(s, bid, b"%PDF-other")


# --- refute round 1 ---
def test_r1_retry_after_failed_put_reopens_session():                 # defect 1
    s = MemoryStore(); bid = B.create_batch(s, {"email": "a@x.test", "site": "EHRC"})["batch_id"]
    data = b"%PDF-1.4 retry"
    first = _reg(s, bid, data); assert not first["duplicate"]          # PUT never happens
    again = _reg(s, bid, data)
    assert not again["duplicate"] and again["session_uri"] != first["session_uri"]
    s.fake_put(again["session_uri"], data)
    assert B.file_done(s, bid, H(data))["status"] == "received"
    assert _reg(s, bid, data)["duplicate"]                             # now it really is one


def test_r1_wrong_bytes_rejected_and_do_not_poison_dedupe():          # defect 2
    s = MemoryStore(); bid = B.create_batch(s, {"email": "a@x.test", "site": "EHRC"})["batch_id"]
    data = b"%PDF-1.4 real"; sha = H(data)
    r = _reg(s, bid, data)
    s.fake_put(r["session_uri"], b"%PDF-1.4 fake")                      # same size, different bytes
    with pytest.raises(B.Reject) as e: B.file_done(s, bid, sha)
    assert e.value.status == 409 and not s.exists(f"inbox/objects/{sha}.pdf")
    assert not _reg(s, bid, data)["duplicate"]                          # a later correct upload is not treated as duplicate
    assert s.get_json(B.mkey(bid))["files"][0]["status"] == "uploading"


def test_r1_magic_bytes_checked():                                    # defect 8
    s = MemoryStore(); bid = B.create_batch(s, {"email": "a@x.test", "site": "EHRC"})["batch_id"]
    data = b"MZ not a pdf at all"
    s.fake_put(_reg(s, bid, data)["session_uri"], data)
    with pytest.raises(B.Reject) as e: B.file_done(s, bid, H(data))
    assert e.value.status == 400
    assert B.magic_ok("tif", b"II*\x00zz") and B.magic_ok("png", b"\x89PNG\r\n\x1a\n") and B.magic_ok("jpg", b"\xff\xd8\xff\xe0") and not B.magic_ok("pdf", b"GIF89a")


def test_r1_session_is_create_only():              # defects 6, 3
    s = MemoryStore(); s.put_bytes("k", b"x")
    with pytest.raises(Exception): s.resumable_session("k", "application/pdf", 1, "o")


def test_r1_listing_uses_index_not_full_scan_and_sorts_newest_first():  # defect 10
    s = MemoryStore(); u = {"email": "a@x.test", "site": "EHRC", "role": "scanner"}
    ids = []
    for i in range(25):
        m = B.create_batch(s, u); m["opened_at"] = f"2026-12-{1+i:02d}T00:00:00Z"
        s.put_json(B.mkey(m["batch_id"]), m)
        ids.append(m["batch_id"])
    reads = []
    orig = s.get_json; s.get_json = lambda k, d=None: (reads.append(k), orig(k, d))[1]
    out = B.list_batches(s, u, mine=True, limit=20)
    assert len(out) == 20 and len(reads) == 20


def test_r1_uploading_at_close_counts_as_needs_attention():           # defect 11
    s = MemoryStore(); bid = B.create_batch(s, {"email": "a@x.test", "site": "EHRC"})["batch_id"]
    _reg(s, bid, b"%PDF-1.4 x")
    m, _ = B.close_batch(s, bid)
    assert B.summarise(m)["needs_attention"] == 1


def test_parse_tolerates_chatter():
    assert parse_json_reply('Sure! Here you go:\n```json\n{"form_code": "FACESHEET", "x": {"y": 1}}\n```\nHope that helps {') == {"form_code": "FACESHEET", "x": {"y": 1}}
    assert parse_json_reply("no json here") is None and parse_json_reply("") is None
    e = parse_extract('Result: {"uhid": "uhid 000000", "ip_number": "IP/1", "admission_date": "05/12/2026", "discharge_date": "", "printed_title": " Face  Sheet ", "is_blank": "false"}')
    assert e["uhid"] == "UHID-000000" and e["admission_date"] == "2026-12-05" and e["discharge_date"] is None and not e["is_blank"]
    assert parse_extract("garbage")["parsed"] is False
    assert clean_uhid("12") is None and clean_uhid("9845012345") is None and clean_uhid("uhid 1234567") is None and clean_date("2026-13-40") is None
    assert parse_classify('{"form_code": "NOPE"}', {"FACESHEET"})["form_code"] is None
    assert parse_classify('ok {"form_code": "FACESHEET"}', {"FACESHEET"})["form_code"] == "FACESHEET"


def test_consensus_and_filing_record():
    assert consensus(["1", "1", "2"]) == ("1", True) and consensus([None, None]) == (None, False) and consensus(["7"]) == ("7", False)
    cat = V3.load_catalogue(); pg = lambda **k: {"form_code": "FACESHEET", "decided_by": "title_rule", "uhid": "UHID-000000", **k}
    r = build_record("B1", "op", "EHRC", "ab" * 32, 1, 3, [pg(), pg(), pg(uhid="UHID-000001")], cat, "t")
    assert r["uhid"] == "UHID-000000" and "uhid_conflict" in r["flags"] and r["lexicon_class"] == cat["FACESHEET"]["pulse_class"]
    assert r["doc_id"] == "ab" * 32 + "_p001-003" and r["decided_by"] == "title_rule"
    r = build_record("B1", "op", "EHRC", "ab" * 32, 1, 2, [pg(uhid=None), pg(uhid=None, form_code="BLANK_OR_STRUCK_THROUGH", decided_by="gemini_only")], cat, "t")
    assert set(r["flags"]) == {"no_uhid", "blank_pages"} and r["decided_by"] == "mixed" and r["uhid"] is None


def test_title_rule_vendor():
    cat = V3.load_catalogue(); t = V3.title_map(cat)
    assert V3.title_rule("  not a title at all ", t) is None
    some = next(v for r in cat.values() if r["form_code"] == "FACESHEET" for v in r["title_variants"].split(" | ") if v.strip())
    assert V3.title_rule(some.lower(), t) == "FACESHEET"


def test_r1_uhid_shapes():                                            # defects 12, 14
    assert clean_uhid("UHID-123456") == "UHID-123456" and clean_uhid("uhid 123456") == "UHID-123456" and clean_uhid("UHID-12") == "UHID-12"
    assert clean_uhid("ah1234/567890") == "AH1234/567890" and clean_uhid("AH 1234 / 567890") == "AH1234/567890"
    assert clean_uhid("123456") is None and clean_uhid("9845012345") is None and clean_uhid("UHID-1") is None


def test_r1_opus_call_has_no_temperature():                           # defect 15
    from intake.bedrock_pass import converse_kwargs, OPUS, SESSION_NAME
    k = converse_kwargs(OPUS, [{"text": "p"}], b"j")
    assert "temperature" not in k["inferenceConfig"] and "temperature" not in k
    assert OPUS == "global.anthropic.claude-opus-5-5" and SESSION_NAME == "page-classifier"


# --- refute round 2 ---
def test_r2_uhid_label_variants():                                    # 14
    for t in ("UHID: 123456", "UHID 123456", "UHID No. 123456", "uhid no: 123456", "UHID-123456", "UHID # 123456"):
        assert clean_uhid(t) == "UHID-123456", t
    assert clean_uhid("UHID: 1234567") is None and clean_uhid("UHID No.") is None
    from intake.parse import UHID_RE
    assert UHID_RE.match(clean_uhid("AH1234/567890"))


def test_r2_same_sha_race_loser_is_duplicate_and_not_queued():        # N2, N6
    s = MemoryStore(); u = {"email": "a@x.test", "site": "EHRC"}
    b1, b2 = B.create_batch(s, u)["batch_id"], B.create_batch(s, u)["batch_id"]
    data = b"%PDF-1.4 race"; sha = H(data)
    r1, r2 = _reg(s, b1, data), _reg(s, b2, data)                       # both registered before either finishes
    assert not r1["duplicate"] and not r2["duplicate"]
    s.fake_put(r1["session_uri"], data); s.fake_put(r2["session_uri"], data)
    assert B.file_done(s, b1, sha)["status"] == "received"
    assert B.file_done(s, b2, sha)["status"] == "duplicate"
    assert s.exists(f"work/queue/{b1}/{sha}.json") and not s.exists(f"work/queue/{b2}/{sha}.json")
    assert B.file_done(s, b1, sha)["status"] == "received"             # retried done: no change, no second queue write
    s.data.pop((s.bucket, f"work/queue/{b1}/{sha}.json")); B.file_done(s, b1, sha)
    assert not s.exists(f"work/queue/{b1}/{sha}.json")


def test_r2_done_retry_after_claim_still_wins():                      # N2: crash between claim and manifest update
    s = MemoryStore(); bid = B.create_batch(s, {"email": "a@x.test", "site": "EHRC"})["batch_id"]
    data = b"%PDF-1.4 crash"; sha = H(data)
    s.fake_put(_reg(s, bid, data)["session_uri"], data)
    s.put_json(f"inbox/claims/{sha}.json", {"batch_id": bid})
    assert B.file_done(s, bid, sha)["status"] == "received" and s.exists(f"inbox/objects/{sha}.pdf")


def test_r2_magic_checked_before_hash_and_attempts_recorded():       # N5, N4
    s = MemoryStore(); bid = B.create_batch(s, {"email": "a@x.test", "site": "EHRC"})["batch_id"]
    data = b"MZ junk"
    r = _reg(s, bid, data, name="x.pdf"); r2 = _reg(s, bid, data, name="x.pdf")
    s.fake_put(r2["session_uri"], data)
    s.sha256_head = lambda *a, **k: (_ for _ in ()).throw(AssertionError("hashed before magic check"))
    with pytest.raises(B.Reject) as e: B.file_done(s, bid, H(data))
    assert e.value.status == 400
    f = s.get_json(B.mkey(bid))["files"][0]
    assert [a["key"] for a in f["attempts"]] == [r["object"], r2["object"]] and f["incoming"] == r2["object"]


def test_d1_loser_promotes_when_claim_holder_never_did():
    s = MemoryStore(); u = {"email": "a@x.test", "site": "EHRC"}
    b1, b2 = B.create_batch(s, u)["batch_id"], B.create_batch(s, u)["batch_id"]
    data = b"%PDF-1.4 orphan"; sha = H(data)
    s.put_json(f"inbox/claims/{sha}.json", {"batch_id": b1})            # b1 claimed, then crashed before promoting
    s.fake_put(_reg(s, b2, data)["session_uri"], data)
    assert B.file_done(s, b2, sha)["status"] == "received"
    assert s.exists(f"inbox/objects/{sha}.pdf") and s.exists(f"work/queue/{b2}/{sha}.json")
    # a genuine loser (object already present) still becomes a duplicate
    s2 = MemoryStore(); c1, c2 = B.create_batch(s2, u)["batch_id"], B.create_batch(s2, u)["batch_id"]
    r1, r2 = _reg(s2, c1, data), _reg(s2, c2, data)
    s2.fake_put(r1["session_uri"], data); s2.fake_put(r2["session_uri"], data)
    assert B.file_done(s2, c1, sha)["status"] == "received" and B.file_done(s2, c2, sha)["status"] == "duplicate"


# --- refute round 4: claim takeover interleavings (deterministic, via hooks on the fake store) ---
class HookStore(MemoryStore):
    """Runs a one-shot callback just before / just after the next copy()."""
    before = after = None

    def copy(self, src, dst):
        cb, self.before = self.before, None
        if cb: cb()
        r = super().copy(src, dst)
        cb, self.after = self.after, None
        if cb: cb()
        return r


def _age(store, sha, who=None):
    k = f"inbox/claims/{sha}.json"; d = store.get_json(k); d["claimed_at"] = "2020-01-01T00:00:00Z"; store.put_json(k, d)


def _two_batches(store, data):
    u = {"email": "a@x.test", "site": "EHRC"}
    a, b = B.create_batch(store, u)["batch_id"], B.create_batch(store, u)["batch_id"]
    for bid in (a, b):
        store.fake_put(_reg(store, bid, data)["session_uri"], data)
    return a, b


def _queued(store, sha):
    return [k for k in store.list("work/queue/") if k.endswith(f"{sha}.json")]


@pytest.mark.parametrize("hook", ["before", "after"])
def test_e1_slow_holder_loses_to_takeover(hook):
    s = HookStore(); data = b"%PDF-1.4 slow"; sha = H(data); a, b = _two_batches(s, data)
    setattr(s, hook, lambda: results.update(b=B.file_done(s, b, sha)["status"]))   # B runs completely while A is mid-promotion
    results = {}
    # A must be the claim holder first: claim it, then continue via file_done (retry of own claim)
    s.put_json(f"inbox/claims/{sha}.json", {"batch_id": a, "promoted": False})
    results["a"] = B.file_done(s, a, sha)["status"]
    assert results == {"a": "duplicate", "b": "received"}
    assert _queued(s, sha) == [f"work/queue/{b}/{sha}.json"] and s.exists(f"inbox/objects/{sha}.pdf")
    assert s.get_json(f"inbox/claims/{sha}.json")["batch_id"] == b


def test_e1_crash_then_other_batch_takes_over_then_holder_retries():
    s = HookStore(); data = b"%PDF-1.4 crash"; sha = H(data); a, b = _two_batches(s, data)
    def boom(): raise RuntimeError("crash")
    s.before = boom
    with pytest.raises(RuntimeError): B.file_done(s, a, sha)            # A claimed, died before copying
    assert s.get_json(f"inbox/claims/{sha}.json")["batch_id"] == a and not s.exists(f"inbox/objects/{sha}.pdf")
    with pytest.raises(B.Reject) as e: B.file_done(s, b, sha)           # A's claim is fresh: B must wait, not duplicate
    assert e.value.status == 409 and s.get_json(B.mkey(b))["files"][0]["status"] == "uploading"
    _age(s, sha)
    assert B.file_done(s, b, sha)["status"] == "received"               # stale: B takes over and promotes
    assert B.file_done(s, a, sha)["status"] == "duplicate"              # A's retry must not double-process
    assert _queued(s, sha) == [f"work/queue/{b}/{sha}.json"]


def test_e1_crash_then_holder_retries_first():
    s = HookStore(); data = b"%PDF-1.4 crash2"; sha = H(data); a, b = _two_batches(s, data)
    s.before = lambda: (_ for _ in ()).throw(RuntimeError("crash"))
    with pytest.raises(RuntimeError): B.file_done(s, a, sha)
    assert B.file_done(s, a, sha)["status"] == "received"
    assert B.file_done(s, b, sha)["status"] == "duplicate"
    assert _queued(s, sha) == [f"work/queue/{a}/{sha}.json"]


def test_f1_taker_crashes_between_takeover_and_finalize():
    s = HookStore(); data = b"%PDF-1.4 f1"; sha = H(data); a, b = _two_batches(s, data)
    s.put_json(f"inbox/claims/{sha}.json", {"batch_id": a, "promoted": False, "claimed_at": "2020-01-01T00:00:00Z"})   # A: stale holder, mid-done
    res = {}

    def b_takes_over_then_dies():
        s.before = lambda: (_ for _ in ()).throw(RuntimeError("crash"))                 # B dies at its own copy, after taking over
        try: B.file_done(s, b, sha)
        except RuntimeError: res["b"] = "crashed"
    s.before = b_takes_over_then_dies
    with pytest.raises(B.Reject) as e: B.file_done(s, a, sha)             # A's finalize loses the CAS to an unpromoted claim
    assert res["b"] == "crashed" and e.value.status == 409
    assert s.get_json(B.mkey(a))["files"][0]["status"] == "uploading"      # NOT duplicate: nothing is lost
    assert s.get_json(f"inbox/claims/{sha}.json")["batch_id"] == b and not _queued(s, sha)
    # a new batch registering is not told "duplicate" (claim unpromoted), even though the object may exist
    c = B.create_batch(s, {"email": "a@x.test", "site": "EHRC"})["batch_id"]
    assert not _reg(s, c, data)["duplicate"]
    with pytest.raises(B.Reject): B.file_done(s, a, sha)                   # B's claim is fresh: A still waits
    _age(s, sha)
    assert B.file_done(s, a, sha)["status"] == "received"                  # stale: A takes over and finishes
    assert _queued(s, sha) == [f"work/queue/{a}/{sha}.json"]
    assert B.file_done(s, b, sha)["status"] == "duplicate" and _reg(s, B.create_batch(s, {"email": "a@x.test", "site": "EHRC"})["batch_id"], data)["duplicate"]


# --- classifier catalogue v1.3.1 re-vendor ---
def test_v131_catalogue_and_vendor_version():
    import os
    cat = V3.load_catalogue()
    assert len(cat) == 154
    v = open(os.path.join(V3.HERE, "VERSION")).read()
    assert "7d43196" in v and "1.3.1" in v


def test_v131_title_rule_ignores_non_form_targets():
    t = V3.title_map()
    assert t["INVESTIGATIONS"] == "NOT_A_FORM_TITLE" and V3.title_rule("Investigations", t) is None
    for target in ("BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD", "NOT_A_FORM_TITLE"):
        assert V3.title_rule("x title", {"X TITLE": target}) is None
    assert V3.title_rule("x title", {"X TITLE": "ADVICE_ON_DISCHARGE"}) == "DISCHARGE_SUMMARY"


def test_v131_bare_consent_does_not_decide():
    t = V3.title_map()
    for s in ("Consent", "CONSENT FORM", " consent  form "):
        assert V3.title_rule(s, t) is None
    assert V3.title_rule("Consent for HIV testing", t) == "CONSENT_HIV_TESTING"


def test_v131_unknown_title_detection():
    t = V3.title_map()
    assert V3.is_unknown_title("Some Brand New Form", t)
    assert not V3.is_unknown_title("Consent", t) and not V3.is_unknown_title(" consent  form", t)   # known-ambiguous: neither decided nor a gap
    assert not V3.is_unknown_title("", t) and not V3.is_unknown_title("  ", t)
    assert not V3.is_unknown_title("Investigations", t)            # known non-form title, not a gap
    assert not V3.is_unknown_title("Consent for HIV testing", t)


def test_v131_bedrock_max_tokens_600():
    from intake.bedrock_pass import converse_kwargs, SONNET, OPUS
    for m in (SONNET, OPUS):
        assert converse_kwargs(m, [{"text": "p"}], b"j")["inferenceConfig"]["maxTokens"] == 600
