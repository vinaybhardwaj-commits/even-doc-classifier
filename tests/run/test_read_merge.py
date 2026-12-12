import json
from classifier.run import read_merge as RM

S = "a" * 64


def pg(n): return {"id": f"{S[:16]}_{n}", "sha256": S, "page": n}


def test_best_engine_wins_and_ids_map_to_page_ids(tmp_path):
    rx = tmp_path / "rx.jsonl"
    rx.write_text("\n".join(json.dumps(r) for r in [
        {"kind": "read", "id": f"{S}_0001", "text": "rx page1", "engine": "sonnet"},
        {"kind": "read", "id": f"{S[:16]}_p1", "text": "rx short page0", "engine": "opus"},          # 1-based short id -> page 0
        {"kind": "extract", "doc_id": "d", "page_ids": [f"{S[:16]}_p1"], "fields": {"report_date": {"value": "2026-01-02", "engine": "x"}}, "identity": {}},
        {"kind": "extract", "doc_id": "d2", "page_ids": ["x", "y"], "fields": {"k": 1}}]))
    t = tmp_path / "out_1.jsonl"
    t.write_text("\n".join(json.dumps(r) for r in [
        {"page_id": f"{S}_0001", "engine": "max-sonnet", "transcription": "old", "fields": {}, "identity": {}},
        {"page_id": f"{S}_0001", "engine": "zen-sonnet", "transcription": "zen", "fields": {}, "identity": {}},
        {"page_id": f"{S}_0001", "engine": "bedrock-sonnet", "transcription": "bedrock", "fields": {}, "identity": {}},
        {"page_id": f"{S}_0002", "engine": "max-opus", "transcription": "p2 opus", "fields": {"a": 1}, "identity": None},
        {"page_id": f"{S}_0002_s0", "engine": "max-opus", "transcription": "strip", "fields": {}, "identity": {}},
        {"page_id": f"{'b' * 64}_0000", "engine": "max-opus", "transcription": "other file", "fields": {}, "identity": {}},
        "garbage"]) .replace('"garbage"', "{bad"))
    rows, summ = RM.merge([pg(0), pg(1), pg(2)], str(rx), [str(t)], log=lambda *a: None)
    by = {r["page_id"]: r for r in rows}
    assert by[f"{S[:16]}_0"]["transcription"] == "rx short page0" and by[f"{S[:16]}_0"]["fields"] == {"report_date": "2026-01-02"}      # opus; single-page extract unwrapped
    assert by[f"{S[:16]}_1"]["transcription"] == "bedrock"                                       # bedrock sonnet beats zen, max-sonnet and rx sonnet
    assert by[f"{S[:16]}_2"]["engine"] == "max-opus" and by[f"{S[:16]}_2"]["fields"] == {"a": 1}
    assert summ["not_in_pages"] == 1 and summ["unmapped_id"] == 1 and summ["malformed"] >= 1 and len(rows) == 3
    assert RM.engine_rank("bedrock-opus") == 0 and RM.engine_rank("zen-sonnet") == 2 and RM.engine_rank("max-sonnet") == 3


def test_text_row_beats_higher_ranked_empty_row_and_empty_only_pages_are_dropped(tmp_path):
    t = tmp_path / "out_1.jsonl"
    t.write_text("\n".join(json.dumps(r) for r in [
        {"page_id": f"{S}_0000", "engine": "max-opus", "transcription": "", "fields": {"a": 1}, "identity": {}},
        {"page_id": f"{S}_0000", "engine": "bedrock-sonnet", "transcription": "text", "fields": {}, "identity": {}},
        {"page_id": f"{S}_0001", "engine": "max-opus", "transcription": "  ", "fields": {"a": 1}, "identity": {}}]))
    rows, summ = RM.merge([pg(0), pg(1)], None, [str(t)], log=lambda *a: None)
    assert [(r["page_id"], r["transcription"]) for r in rows] == [(f"{S[:16]}_0", "text")] and summ["empty_text_dropped"] == 1
    rows, _ = RM.merge([pg(0), pg(1)], None, [str(t)], log=lambda *a: None, require_text=False)
    assert len(rows) == 2
