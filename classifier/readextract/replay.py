"""Offline replay of the OCR bake-off (no network). Feeds the stored sample (id -> stratum), the per-engine stored outputs and
scores.json through the router and shows that it picks the engine the tables say, and what that costs.
Numbers only: no page text or ids are printed.  python -m classifier.readextract.replay [WORK_DIR]"""
import json, os, sys
from . import router

STRATUM_FLAGS = {"handwritten": (True, False), "kannada": (False, True)}   # everything else: printed (False, False)
READERS = ("sonnet", "opus")


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8")] if os.path.exists(p) else []


def replay(work):
    sample = json.load(open(os.path.join(work, "sample.json")))
    scores = json.load(open(os.path.join(work, "scores.json")))
    stored = {e: {r["id"]: r for r in jl(os.path.join(work, "out", f"{e}.text.jsonl")) if "error" not in r} for e in READERS}
    rows = {}
    for st, ids in sample.items():
        if not isinstance(ids, list):
            continue
        hw, kn = STRATUM_FLAGS.get(st, (False, False))
        picks = {}
        for i in ids:
            picks[i] = router.read_engine(hw, kn)[0]
        engine = set(picks.values())
        assert len(engine) == 1, st
        engine = engine.pop()
        cer = {e: scores[e][st]["cer"] for e in READERS}
        acc = {e: scores[e][st]["field_acc"] for e in READERS}
        have = [i for i in ids if i in stored[engine]]
        rows[st] = {"n": len(ids), "router": engine, "table_best_cer": min(READERS, key=cer.get), "cer": cer, "field_acc": acc,
                    "stored_for_router_engine": len(have), "cost_per_page": scores[engine][st]["cost_per_page"],
                    "routed_cer": cer[engine]}
    n = sum(r["n"] for r in rows.values())
    return {"strata": rows, "routed_cer": sum(r["routed_cer"] * r["n"] for r in rows.values()) / n,
            "routed_cost_per_page": sum(r["cost_per_page"] * r["n"] for r in rows.values()) / n,
            "all_opus_cost_per_page": sum(scores["opus"][s]["cost_per_page"] * r["n"] for s, r in rows.items()) / n,
            "all_sonnet_cost_per_page": sum(scores["sonnet"][s]["cost_per_page"] * r["n"] for s, r in rows.items()) / n}


# ---- $/1000 pages for the EHRC mix --------------------------------------------------------------------------------
# Measured per-page costs from the two benches (assumed list prices, unverified). Everything marked ASSUMED is a guess to be replaced by a run.
READ_USD = {"sonnet": 0.0207, "opus_handwritten": 0.0295, "opus_kannada": 0.0757}
EXTRACT_USD = {"LAB_REPORT_flash": 0.0021, "sonnet": 0.011}      # sonnet: discharge 0.0110, prescription 0.0112 (docs bench); other classes ASSUMED the same
FLAG_USD = 0.0005                                                  # ASSUMED: Flash yes/no, ~1.5k image tokens in, ~10 out
KANNADA_SHARE = 31 / 500                                           # bake-off Kannada screen hits on random pages
LAB_ESCALATION = 0.20                                              # ASSUMED, not measured


def estimate(labels_path, hw_codes=(), flags_known=False):
    """Expected USD per 1000 pages for the label mix in labels_path (jsonl with form_code or l1)."""
    from . import schemas
    cnt = {}
    for r in jl(labels_path):
        cls = router.resolve_class(r.get("form_code") or r.get("l1"), r.get("l1"))
        hw = bool(router.label_hints(r.get("form_code"))) or r.get("form_code") in hw_codes
        k = (cls, hw)
        cnt[k] = cnt.get(k, 0) + 1
    n = sum(cnt.values())
    tot = {"read": 0.0, "extract": 0.0, "flags": 0.0}
    for (cls, hw), c in cnt.items():
        if router.reads(cls):
            kn = KANNADA_SHARE
            r = (1 - kn) * (READ_USD["opus_handwritten"] if hw else READ_USD["sonnet"]) + kn * READ_USD["opus_kannada"]
            tot["read"] += c * r
            tot["flags"] += c * (0 if (flags_known or hw) else FLAG_USD)
        plan = router.extract_plan(cls)
        if plan:
            e = EXTRACT_USD["LAB_REPORT_flash"] + LAB_ESCALATION * EXTRACT_USD["sonnet"] if cls == "LAB_REPORT" else EXTRACT_USD["sonnet"]
            tot["extract"] += c * e
    per1000 = {k: round(v / n * 1000, 2) for k, v in tot.items()}
    per1000["total"] = round(sum(per1000.values()), 2)
    return {"pages": n, "usd_per_1000": per1000, "class_share": {c: round(sum(v for (cc, _), v in cnt.items() if cc == c) / n, 3) for c in sorted({c for c, _ in cnt})}}


if __name__ == "__main__":
    w = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/rcr/ocr_bakeoff")
    print(json.dumps(replay(w), indent=1))
    if len(sys.argv) > 2:
        from classifier.ocr.sample import STRATA
        print(json.dumps(estimate(sys.argv[2], hw_codes=set(STRATA["handwritten"][1])), indent=1))


# ---- v2.1 $/1000 ------------------------------------------------------------------------------------------------------
# Measured on the 46-page pilot (Sonnet/Opus combined call vs the v2 READ-only call on the same pages): combined / read cost ratio.
COMBINED_RATIO = {"sonnet": 1.10, "opus": 1.08}
TABLE_SHARE = 0.12           # share of Sonnet-route pages the ruled-table detector sends down the v2 two-call path (400 random EHRC pages)
BATCH_DISCOUNT = 0.5         # applies to model tokens; the Flash flag detector stays real-time. Batch prompt caching: unverified, none assumed (real-time prefix < 1024 tokens: no caching either)


def estimate21(labels_path, hw_codes=(), flags_known=False, table_share=TABLE_SHARE):
    """Expected USD per 1000 pages for v2.1 hybrid (combined call on printed pages only, v2 two calls elsewhere, no cheap reader): real-time and batch."""
    cnt = {}
    for r in jl(labels_path):
        cls = router.resolve_class(r.get("form_code") or r.get("l1"), r.get("l1"))
        hw = bool(router.label_hints(r.get("form_code"))) or r.get("form_code") in hw_codes
        cnt[(cls, hw)] = cnt.get((cls, hw), 0) + 1
    n = sum(cnt.values())
    tok = flags = 0.0
    for (cls, hw), c in cnt.items():
        if not router.reads(cls):
            continue
        extracts = router.extract_plan(cls) is not None
        kn = KANNADA_SHARE
        ex = EXTRACT_USD["sonnet"] if extracts else 0.0      # hybrid: handwritten and Kannada keep the v2 two calls (Opus read + Sonnet extract)
        if hw:
            per = (1 - kn) * (READ_USD["opus_handwritten"] + ex) + kn * (READ_USD["opus_kannada"] + ex)
        else:
            v2_sonnet = READ_USD["sonnet"] + (EXTRACT_USD["sonnet"] if extracts else 0.0)
            comb = READ_USD["sonnet"] * (COMBINED_RATIO["sonnet"] if extracts else 1.0)
            per_s = table_share * v2_sonnet + (1 - table_share) * comb
            per = (1 - kn) * per_s + kn * (READ_USD["opus_kannada"] + ex)
            flags += c * (0 if flags_known else FLAG_USD)
        tok += c * per
    rt = {"tokens": round(tok / n * 1000, 2), "flags": round(flags / n * 1000, 2)}
    rt["total"] = round(rt["tokens"] + rt["flags"], 2)
    bt = {"tokens": round(tok / n * 1000 * BATCH_DISCOUNT, 2), "flags": rt["flags"]}
    bt["total"] = round(bt["tokens"] + bt["flags"], 2)
    return {"pages": n, "realtime_usd_per_1000": rt, "batch_usd_per_1000": bt}
