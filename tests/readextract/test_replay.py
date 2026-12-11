"""Replay the bake-off's stored outputs through the router (no network). Synthetic fixture in git; the real stored run is used when present."""
import json, os, pytest
from classifier.readextract import replay

STRATA = {"printed_filled": 3, "handwritten": 2, "tables": 2, "outside_reports": 2, "poor_scans": 2, "kannada": 2}
# per-stratum (sonnet cer, opus cer, sonnet acc, opus acc), shaped like results/OCR-BAKEOFF-2026-12-11.md
T = {"printed_filled": (.032, .025, .975, .980), "handwritten": (.144, .088, .941, .928), "tables": (.153, .271, .975, .988),
     "outside_reports": (.099, .018, .81, .81), "poor_scans": (.065, .202, .893, .893), "kannada": (.067, .045, .878, .902)}

@pytest.fixture
def work(tmp_path):
    (tmp_path / "out").mkdir()
    sample = {s: [f"{s}{i}" for i in range(n)] for s, n in STRATA.items()}
    json.dump(sample, open(tmp_path / "sample.json", "w"))
    sc = {e: {s: {"cer": T[s][k], "field_acc": T[s][2 + k], "cost_per_page": c} for s in STRATA} for k, (e, c) in enumerate([("sonnet", .02), ("opus", .04)])}
    json.dump(sc, open(tmp_path / "scores.json", "w"))
    for e in ("sonnet", "opus"):
        with open(tmp_path / "out" / f"{e}.text.jsonl", "w") as f:
            for ids in sample.values():
                for i in ids: f.write(json.dumps({"id": i, "text": "x", "in_tok": 1, "out_tok": 1}) + "\n")
    return str(tmp_path)

def test_router_matches_tables(work):
    r = replay.replay(work)["strata"]
    assert {s: r[s]["router"] for s in r} == {"printed_filled": "sonnet", "handwritten": "opus", "tables": "sonnet", "outside_reports": "sonnet", "poor_scans": "sonnet", "kannada": "opus"}
    # where the router differs from the lowest-CER engine, field accuracy is within 1 point (so the cheaper engine is the deliberate choice)
    for s, x in r.items():
        if x["router"] != x["table_best_cer"]:
            assert s in ("printed_filled", "outside_reports")
            assert abs(x["field_acc"]["sonnet"] - x["field_acc"]["opus"]) <= 0.01
    assert all(x["stored_for_router_engine"] == x["n"] for x in r.values())

def test_routed_beats_all_sonnet_on_cer_and_all_opus_on_cost(work):
    r = replay.replay(work)
    assert r["routed_cost_per_page"] < r["all_opus_cost_per_page"]
    sonnet_cer = sum(T[s][0] * n for s, n in STRATA.items()) / sum(STRATA.values())
    assert r["routed_cer"] < sonnet_cer

REAL = os.path.expanduser("~/rcr/ocr_bakeoff")
@pytest.mark.skipif(not os.path.exists(os.path.join(REAL, "scores.json")), reason="stored bake-off run not on this machine")
def test_real_stored_run():
    r = replay.replay(REAL)["strata"]
    assert r["handwritten"]["router"] == r["handwritten"]["table_best_cer"] == "opus"
    assert r["kannada"]["router"] == r["kannada"]["table_best_cer"] == "opus"
    assert r["poor_scans"]["router"] == r["poor_scans"]["table_best_cer"] == "sonnet"
    assert r["tables"]["router"] == r["tables"]["table_best_cer"] == "sonnet"
    assert sum(x["n"] for x in r.values()) == 200

def test_estimate_synthetic(tmp_path):
    p = tmp_path / "l.jsonl"
    p.write_text("\n".join(json.dumps({"id": str(i), "form_code": c}) for i, c in enumerate(["PRESCRIPTION", "LAB_REPORT", "BLANK", "HANDWRITTEN_NOTE_UNTITLED"])))
    e = replay.estimate(str(p))
    assert e["pages"] == 4 and 0 < e["usd_per_1000"]["total"] < 100
