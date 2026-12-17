"""C10 live proof (no new data): run the production cascade (classifier.run.c10: ModalC10 + Thresholds + cascade) on the 396 blind answer-key pages from stored images,
pipeline label (stored key-run label) for every UNSURE / failed page. Reports accuracy vs the answer keys, MedGemma / fallback share, Modal wall and cost per 1,000 pages.
python medgemma/cycle/c10_live_proof.py --thresholds routing/c10-thresholds-95.json --out .bc/proof95.json   (needs ~/.modal.toml; calls the deployed mrd-medgemma app, key ft/26b-c10)"""
import argparse, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, "..")); sys.path.insert(0, os.path.join(HERE, "..", ".."))
from cycle import r8_score as S8
from r8_eval import find
from classifier.run import c10 as K
A100_USD_PER_S = 2.50 / 3600          # Modal A100-80GB list price (approx.)
def main(a):
    T = S8.truth(); ids = sorted(T); d = "/tmp/c10proof/imgs"; os.makedirs(d, exist_ok=True); paths = {}
    for i in ids:
        p = f"{d}/{i}.jpg"
        if not os.path.exists(p): open(p, "wb").write(find(i))
        paths[i] = p
    thr = K.Thresholds.load(a.thresholds); sysm = K.system_prompt("routing/c10-system-prompt.txt")
    be = K.ModalC10("ft/26b-c10", sysm, gpu="A100", batch=a.batch, concurrency=a.concurrency, timeout_s=1200)
    t0 = time.time(); rows = K.cascade(paths, be, thr, cache_path=a.cache); wall = time.time() - t0
    casc = lambda i: {"form_code": rows[i]["form_code"] if rows[i]["backend_used"] == "medgemma_c10" else T[i]["panel"]}
    pip = lambda i: {"form_code": T[i]["panel"]}; c10 = lambda i: {"form_code": rows[i]["form_code"] or "UNSURE"}
    out = {"thresholds": os.path.basename(a.thresholds), "target": thr.target, "n": len(ids), "wall_s": round(wall, 1), "summary": K.summarize(rows, be, thr), "slices": {}}
    for h in ("EHRC", "EHBR", "both"):
        for t in ("all", "titled", "untitled"):
            s = [i for i in ids if (h == "both" or T[i]["hosp"] == h) and (t == "all" or T[i]["titled"] == (t == "titled"))]
            c, k, p = S8.stats(s, T, c10), S8.stats(s, T, casc), S8.stats(s, T, pip)
            out["slices"][f"{h} {t}"] = {"n": len(s), "c10_acc_ans": round(c["acc_ans"], 4), "c10_unsure": round(c["unsure"], 4), "cascade": round(k["acc_all"], 4), "pipeline": round(p["acc_all"], 4), "cascade_minus_pipeline_pages": k["correct"] - p["correct"]}
    cost = max(be.stats["wall_s"], wall) * A100_USD_PER_S
    out["modal"] = {"container_wall_s_in_calls": round(be.stats["gpu_s"], 1), "client_wall_s": round(wall, 1), "usd_upper_est": round(cost, 2), "usd_per_1000_pages_upper_est": round(1000 * cost / len(ids), 2), "wall_s_per_1000_pages": round(1000 * wall / len(ids), 0), "usd_per_1000_pages_container_only": round(1000 * be.stats["gpu_s"] * A100_USD_PER_S / len(ids), 2)}
    json.dump(out, open(a.out, "w"), indent=1); print(json.dumps(out, indent=1))
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--thresholds", required=True); ap.add_argument("--out", required=True); ap.add_argument("--cache", default="/tmp/c10proof/c10_rows.jsonl")
    ap.add_argument("--batch", type=int, default=32); ap.add_argument("--concurrency", type=int, default=2); main(ap.parse_args())
