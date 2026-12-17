"""C10 -> Opus-blind-on-UNSURE proof on the 396 blind key pages (V 17 Dec 22:45: no Sonnet, no old pipeline, Opus <= 5% of pages). C10 answers/confidences = the real Modal run of c10_live_proof.py (cached rows);
the cov95 threshold is applied here, the <=5% lowest-confidence pages go to Opus 5.5 with the blind prompt via Bedrock (classifier.run.opus_blind). Run with ~/mrdcls-venv/bin/python.
python medgemma/cycle/c10_live_proof2.py --rows /tmp/c10proof/c10_rows.jsonl --thresholds routing/c10-thresholds-cov95.json --out .bc/proof_opus.json [--no-opus]"""
import argparse, collections, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, "..")); sys.path.insert(0, os.path.join(HERE, "..", ".."))
import types
sys.modules.setdefault("modal", types.ModuleType("modal"))        # r8_eval imports run_bench -> modal; not needed here
from cycle import r8_score as S8
from classifier.run import c10 as K
from classifier.run.opus_blind import OpusBlind
PN = {"PROGRESS_NOTE", "HANDWRITTEN_NOTE_UNTITLED"}
def main(a):
    T = S8.truth(); cached = {json.loads(l)["id"]: json.loads(l) for l in open(a.rows)}; thr = K.Thresholds.load(a.thresholds); pages = {i: f"/tmp/c10proof/imgs/{i}.jpg" for i in T}; rows = {}
    for i in sorted(T):
        c = cached[i]; row = {"id": i, "medgemma_code": c["medgemma_code"], "medgemma_conf": c["medgemma_conf"], "title_text": c["title_text"], "blank": c["blank"], "form_code": None, "backend_used": "pipeline", "fallback_reason": None}
        ok_ = c["medgemma_code"] not in (None, "", "UNSURE") and c["medgemma_conf"] is not None
        row["margin"] = round(c["medgemma_conf"] / max(thr.threshold(c["medgemma_code"], c["title_text"]), 1e-9), 4) if ok_ else -1.0
        d, why = thr.decide(c["medgemma_code"], c["medgemma_conf"], c["title_text"])
        if d != "UNSURE": row.update(form_code=d, backend_used="medgemma_c10")
        else: row["fallback_reason"] = why
        rows[i] = row
    nfb = sum(r["backend_used"] == "pipeline" for r in rows.values()); op = OpusBlind() if not a.no_opus else type("N", (), {"classify": lambda s, it: {i: {"error": "skipped"} for i, _ in it}})()
    rows = K.apply_opus(rows, pages, op, 0.05, cache_path=a.opus_cache)
    pred = lambda i: {"form_code": rows[i]["form_code"]}; pip = lambda i: {"form_code": T[i]["panel"]}; raw = lambda i: {"form_code": rows[i]["medgemma_code"]}
    out = {"threshold": thr.global_thr, "n": len(rows), "c10_unsure_before_cap": nfb, "summary": K.summarize(rows, None, thr), "opus_calls": getattr(op, "calls", 0), "slices": {}}
    for h in ("EHRC", "EHBR", "both"):
        for t in ("all", "titled", "untitled"):
            s = [i for i in T if (h == "both" or T[i]["hosp"] == h) and (t == "all" or T[i]["titled"] == (t == "titled"))]
            f, p = S8.stats(s, T, pred), S8.stats(s, T, pip); r0 = S8.stats(s, T, raw)
            kept = [i for i in s if rows[i]["backend_used"] == "medgemma_c10"]; ok = sum(rows[i]["form_code"] == T[i]["truth"] for i in kept)
            op_ids = [i for i in s if rows[i]["backend_used"] == "opus_blind"]; ook = sum(rows[i]["form_code"] == T[i]["truth"] for i in op_ids)
            out["slices"][f"{h} {t}"] = {"n": len(s), "final_acc": round(f["acc_all"], 4), "pipeline_acc": round(p["acc_all"], 4), "c10_raw_all_pages_acc": round(r0["acc_all"], 4), "c10_kept_n": len(kept), "c10_kept_acc": round(ok / max(1, len(kept)), 4), "opus_n": len(op_ids), "opus_acc": round(ook / max(1, len(op_ids)), 4) if op_ids else None, "final_minus_pipeline_pages": f["correct"] - p["correct"]}
    # PROGRESS_NOTE ruling: how many errors are PROGRESS_NOTE <-> HANDWRITTEN_NOTE_UNTITLED mix-ups
    def conf(f): return [(T[i]["truth"], f(i)) for i in T if f(i) not in (None, T[i]["truth"]) and {T[i]["truth"], f(i)} <= PN]
    fin = lambda i: rows[i]["form_code"]; out["progress_note_ruling"] = {"final_errors_that_are_PN_vs_HNU": len(conf(fin)), "pipeline_errors_that_are_PN_vs_HNU": len(conf(lambda i: T[i]["panel"])), "c10_unsure_pages_truth_in_PN_HNU": sum(1 for i in T if rows[i]["backend_used"] != "medgemma_c10" and T[i]["truth"] in PN or (rows[i]["fallback_reason"] and T[i]["truth"] in PN)),
        "key_truth_counts": {c: sum(1 for i in T if T[i]["truth"] == c) for c in PN}}
    out["opus_pages"] = [{"truth": T[i]["truth"], "c10": rows[i]["medgemma_code"], "c10_conf": rows[i]["medgemma_conf"], "final": rows[i]["form_code"], "by": rows[i]["backend_used"]} for i in rows if rows[i]["backend_used"] != "medgemma_c10"]
    json.dump(out, open(a.out, "w"), indent=1); print(json.dumps({k: v for k, v in out.items() if k != "opus_pages"}, indent=1))
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--rows", required=True); ap.add_argument("--thresholds", required=True); ap.add_argument("--out", required=True); ap.add_argument("--opus-cache", default="/tmp/c10proof/opus_blind.jsonl"); ap.add_argument("--no-opus", action="store_true"); main(ap.parse_args())
