import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "classifier", "novelty"))
import flag, cluster, propose

TITLES = {"DISCHARGE SUMMARY": "DISCHARGE_SUMMARY", "NURSING NOTES": "NURSING_NOTES"}
CATCH = {"OTHER", "NOT_A_FORM_TITLE"}


def fp(votes, title="", final="X", **k): return flag.flag_page("p", title, votes, final, TITLES, CATCH, **k)


def test_norm_title_folds_case_punct_ocr():
    assert flag.norm_title("  Discharge-Summary: ") == "DISCHARGE SUMMARY"
    assert flag.norm_title("D1SCHARGE SUMMARY") == "DISCHARGE SUMMARY"


def test_title_fuzz_threshold():
    assert flag.title_match("Discharge Sumary", TITLES)[1] == "DISCHARGE_SUMMARY"
    r, c = flag.title_match("Nutrition Screening Form", TITLES)
    assert c is None and r < 0.85
    assert flag.title_match("", TITLES) == (0.0, None)


def test_flag_title_reason():
    assert fp({}, title="Wound Care Chart")["reasons"] == ["no_title_match"]
    assert fp({}, title="Discharge Summary")["reasons"] == []
    assert fp({}, title="")["reasons"] == []        # untitled alone is not a flag


def test_flag_agreement_boundary():
    M = ["gflash", "kimi", "qwen3vl", "gemma3", "mistral3", "novapro", "glite", "sonnet", "opus"]   # denominator is 9 (panel_decide)
    ok = {m: "A" for m in M[:6]} | {M[6]: "B", M[7]: "C", M[8]: "D"}                              # 6/9 = 0.667
    assert "low_agreement" not in fp(ok)["reasons"]
    assert "low_agreement" in fp({m: "A" for m in M[:5]} | {m: "B" for m in M[5:]})["reasons"]   # 5/9 = 0.556
    assert "low_agreement" in fp({m: "A" for m in M[:5]})["reasons"]                             # missing models count against
    assert "low_agreement" not in fp({"a": "INVALID:x"})["reasons"]                             # no valid votes: not judged


def test_flag_catch_all_and_blank_not_flagged():
    assert fp({"a": "OTHER"}, final="OTHER")["reasons"] == ["catch_all"]
    assert fp({"a": "B"}, final="BLANK_OR_STRUCK_THROUGH")["reasons"] == []


def test_catalogue_catch_all_excludes_blank():
    _, catch, _ = flag.load_catalogue()
    assert "NOT_A_FORM_TITLE" in catch and "BLANK_OR_STRUCK_THROUGH" not in catch


def P(i, votes, title=""): return {"id": i, "title": title, "votes": votes}


def test_cluster_by_title_then_multiset_singletons():
    pages = [P("a", {"m1": "X", "m2": "Y"}), P("b", {"m1": "Y", "m2": "X"}), P("c", {"m1": "Z"}),
             P("d", {"m1": "X"}, "wound chart"), P("e", {"m1": "X"}, "WOUND-CHART")]
    cl = cluster.cluster(pages)
    sets = sorted(sorted(v) for v in cl.values())
    assert sets == [["a", "b"], ["c"], ["d", "e"]]
    assert len(cl) == 3 and list(cl)[0] == "C001"


def test_system_identical_and_cache_point_last():
    rows = [{"form_code": "A", "form_name": "a", "family": "F", "pulse_class": "P", "untitled_cues": "c"}]
    r1 = propose.build_request([(b"1", "png")], {"A": 2}, rows); r2 = propose.build_request([(b"2", "png")] * 3, {"B": 1}, rows)
    assert r1["system"] == r2["system"] and json.dumps(r1["system"]) == json.dumps(r2["system"])
    assert r1["system"][-1] == {"cachePoint": {"type": "default"}} and "ttl" not in json.dumps(r1["system"])
    assert "A | a | F | P | c" in r1["system"][0]["text"]


def test_max_five_samples():
    r = propose.build_request([(b"x", "png")] * 9, {})
    assert sum("image" in c for c in r["messages"][0]["content"]) == 5


class Mock:
    def __init__(self, replies): self.replies, self.calls = list(replies), []
    def converse(self, **kw):
        self.calls.append(kw); t = self.replies.pop(0)
        return {"output": {"message": {"content": [{"text": t}]}}, "usage": {"inputTokens": 10, "outputTokens": 5, "cacheReadInputTokens": 100}}


def test_propose_parse_retry_and_cost():
    ok = json.dumps({"decision": "new", "existing_code": "", "reason": "r", "new": {"code": "N", "title": "T", "title_variants": ["a", "b"]}})
    m = Mock(["junk", "prefix " + ok])
    p, u = propose.propose(m, [(b"x", "png")], {"A": 1}, sleep=lambda s: None)
    assert p["decision"] == "new" and len(m.calls) == 2
    row = propose.proposal_row("C001", 2, p)
    assert row["code"] == "N" and row["title_variants"] == "a | b"
    c = propose.cost([u, u]); assert c["cache_read"] == 200 and c["usd"] > 0


def test_propose_gives_error_after_retries():
    m = Mock(["x", "y", "z"])
    p, _ = propose.propose(m, [(b"x", "png")], {}, sleep=lambda s: None)
    assert p["decision"] == "error"


def test_cache_check_three_calls_same_system():
    m = Mock(["{}"] * 3)
    propose.cache_check(m, [(b"x", "png")], {}); assert len(m.calls) == 3
    assert len({json.dumps(c["system"]) for c in m.calls}) == 1
