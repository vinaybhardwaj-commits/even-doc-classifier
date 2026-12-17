"""Proof of the MedGemma read cascade on the OCR-200 bake-off (no new data; Reader A as the stand-in reader). Everything private lives in ~/rcr/mread_proof (page text), outside the repo.
  collect : Reader A over the 200 pages with token log-probs + runaway guard (<= 2 containers: eval)   -> mread_proof/readerA_conf.jsonl, gpu seconds in runs.jsonl
  report  : split by stratum (seeded), fit per-type thresholds on one half, run the cascade on the other half (Opus capped at floor(5%) of its pages, image-only real Bedrock calls), swap halves,
            -> numbers only: mread_proof/proof.json + printed tables. Usage: python -m classifier.run.mread_proof collect|report [--write-thresholds routing/mrd-read-thresholds-readerA.json]"""
import argparse, collections, json, math, os, random, statistics as st, sys, time
from classifier.ocr import common as oc, metrics
from classifier.ocr.bench import sample_ids
from . import mreader as M

DIR = os.path.expanduser("~/rcr/mread_proof"); CONF = f"{DIR}/readerA_conf.jsonl"; OPUS = f"{DIR}/opus_calls.jsonl"; GPU_USD_HR = 2.50      # A100 list price (medgemma/report_mg.py)
ADAPTER = "readerA"; KEY = "ft/26b-readerA"


def collect(limit=None):
    os.makedirs(DIR, exist_ok=True)
    done = {json.loads(l)["id"] for l in open(CONF)} if os.path.exists(CONF) else set()
    ids = [i for i, _ in sample_ids(f"{oc.WORK}/sample.json") if i not in done][:limit]
    be = M.ModalReader(KEY, gpu="A100", concurrency=2, batch=16, timeout_s=1500)      # <= 2 containers: eval
    items = [(i, oc.page_jpeg(i)) for i in ids]; t0 = time.time(); res = be.read(items)
    with open(CONF, "a") as f:
        for i in ids: f.write(json.dumps(dict(id=i, **res[i]), ensure_ascii=False) + "\n")
    with open(os.path.expanduser("~/rcr/medgemma/runs.jsonl"), "a") as f: f.write(json.dumps(dict(name="readerA_conf", key=KEY, gpu="A100", task="mread-proof", pages=len(ids), gpu_s=be.stats["gpu_s"], ts=time.time())) + "\n")
    print("collected", len(ids), "errors", sum(1 for r in res.values() if r.get("error")), "gpu_s", round(be.stats["gpu_s"]), "wall_s", round(time.time() - t0))


def load():
    strata = dict(sample_ids(f"{oc.WORK}/sample.json")); ref = {r["id"]: r["text"] for r in oc.read_jsonl(f"{oc.WORK}/out/reference.jsonl") if "error" not in r}
    conf = {r["id"]: r for r in oc.read_jsonl(CONF)}; opus_old = {r["id"]: r for r in oc.read_jsonl(f"{oc.WORK}/out/opus.text.jsonl") if "error" not in r}
    ids = sorted(i for i in strata if i in ref and i in conf and not conf[i].get("error"))
    return ids, strata, ref, conf, opus_old


def split(ids, strata, seed=17):
    """stratified 50/50 split: each stratum shuffled with a fixed seed, alternate pages to A and B"""
    rnd = random.Random(seed); A, B = [], []
    for s in sorted(set(strata[i] for i in ids)):
        L = [i for i in ids if strata[i] == s]; rnd.shuffle(L); A += L[0::2]; B += L[1::2]
    return sorted(A), sorted(B)


def fit_thresholds(fit_ids, strata, ref, conf, budget=0.05):
    """Per page type: a cut on the page confidence. The Opus budget (budget x pages) is shared out over the types in proportion to their excess error (mean CER of the fit pages), so the types where
    MedGemma is worst get the most Opus pages; each type's cut = the confidence quantile that selects its share (at least 1 page and at most half of the type). Pages with no confidence / runaway / empty
    are counted against the budget first (they are UNSURE whatever the cut)."""
    by = collections.defaultdict(list)
    for i in fit_ids: by[strata[i]].append(i)
    hard = sum(1 for i in fit_ids if conf[i].get("runaway") or not (conf[i].get("text") or "").strip() or conf[i].get("conf") is None)
    room = max(0.0, budget * len(fit_ids) - hard); cer = {t: st.mean(metrics.cer(conf[i]["text"], ref[i]) for i in L) for t, L in by.items()}; tot = sum(cer.values()) or 1.0; types, share = {}, {}
    for t, L in by.items():
        k = max(1, min(len(L) // 2, round(room * cer[t] / tot))); cs = sorted(conf[i]["conf"] for i in L if conf[i].get("conf") is not None)
        # cut halfway between the k-th and (k+1)-th lowest confidence: the k lowest are below it
        types[t] = round((cs[k - 1] + cs[min(k, len(cs) - 1)]) / 2, 6) if cs else 1.0; share[t] = round(k / len(L), 3)
    allc = sorted(conf[i]["conf"] for i in fit_ids if conf[i].get("conf") is not None)
    default = round(allc[max(0, int(budget * len(allc)) - 1)], 6) if allc else 1.0
    return {"adapter": ADAPTER, "metric": "exp_mean_logprob", "target": 1 - budget, "types": types, "default": default, "fit": {"pages": len(fit_ids), "split_seed": 17, "share_per_type": share, "mean_cer_per_type": {t: round(v, 4) for t, v in cer.items()},
            "source": "OCR-200 bake-off, Reader A (ft/26b-readerA), stratified half; no patient data in this file"}}


class RecordedOpus:
    """Real image-only Opus calls through M.OpusRead; every successful answer is cached in OPUS so a rerun never pays twice. Counts calls and USD."""
    def __init__(self):
        self.real = M.OpusRead(); self.cache = {r["id"]: r["res"] for r in oc.read_jsonl(OPUS)}; self.usd = 0.0; self.calls = 0
    def read(self, items):
        todo = [(i, j) for i, j in items if i not in self.cache]; got = self.real.read(todo) if todo else {}; self.calls += len(todo)
        with open(OPUS, "a") as f:
            for i, r in got.items():
                if M.opus_ok(r): f.write(json.dumps(dict(id=i, res=r), ensure_ascii=False) + "\n"); self.usd += r.get("usd") or 0.0
        self.cache.update({i: r for i, r in got.items() if M.opus_ok(r)})
        return {i: self.cache.get(i) or got.get(i) or {"error": "missing"} for i, _ in items}


def cascade_cer(test_ids, thr, strata, ref, conf, opus):
    """run the real read_cascade / apply_opus on the test pages with the recorded MedGemma outputs and real Opus calls -> per-page rows with CER"""
    class Rec:      # the recorded Reader A outputs stand in for the Modal call
        key = KEY; stats = {}
        def read(self, items): return {i: {"text": conf[i]["text"], "conf": conf[i]["conf"], "finish": conf[i].get("finish"), "runaway": conf[i].get("runaway"), "out_tok": conf[i].get("out_tok")} for i, _ in items}
    paths = {i: os.path.join(oc.PAGES, i + ".png") for i in test_ids}
    rows = M.read_cascade(paths, Rec(), thr, hints=dict(strata))
    rows = M.apply_opus(rows, paths, opus, 0.05)
    for i, r in rows.items(): r["cer_final"] = metrics.cer(r["text"], ref[i]); r["cer_medgemma"] = metrics.cer(r["medgemma_text"], ref[i])
    return rows


def table(rows, strata, label):
    by = collections.defaultdict(list)
    for i, r in rows.items(): by[strata[i]].append(r); by["ALL"].append(r)
    out = {}
    for k, L in by.items():
        out[k] = {"n": len(L), "cer_medgemma_only": st.mean(r["cer_medgemma"] for r in L), "cer_cascade": st.mean(r["cer_final"] for r in L), "median_medgemma_only": st.median(r["cer_medgemma"] for r in L),
                  "median_cascade": st.median(r["cer_final"] for r in L), "opus_pages": sum(r["read_backend"] == "opus" for r in L), "unsure_pages": sum(1 for r in L if r["read_fallback_reason"]),
                  "lowconf_kept": sum(r["read_backend"] == "medgemma_r_lowconf" for r in L)}
    print(f"\n== {label}"); print("stratum | n | CER MedGemma only | CER cascade 95/5 | median MG | median cascade | Opus pages | UNSURE | kept lowconf")
    for k in sorted(out, key=lambda x: (x == "ALL", x)):
        o = out[k]; print(f"{k} | {o['n']} | {o['cer_medgemma_only']*100:.1f}% | {o['cer_cascade']*100:.1f}% | {o['median_medgemma_only']*100:.1f}% | {o['median_cascade']*100:.1f}% | {o['opus_pages']} | {o['unsure_pages']} | {o['lowconf_kept']}")
    return out


def report(write_thr=None):
    ids, strata, ref, conf, opus_old = load(); A, B = split(ids, strata); opus = RecordedOpus(); res = {"pages": len(ids), "halves": [len(A), len(B)]}
    thrA = fit_thresholds(A, strata, ref, conf); thrB = fit_thresholds(B, strata, ref, conf)
    tA, tB = M.ReadThresholds(thrA, "A"), M.ReadThresholds(thrB, "B")
    r1 = cascade_cer(B, tA, strata, ref, conf, opus); res["fitA_reportB"] = table(r1, strata, "fit on half A -> report half B (held out)")
    r2 = cascade_cer(A, tB, strata, ref, conf, opus); res["fitB_reportA"] = table(r2, strata, "fit on half B -> report half A (held out)")
    allr = {**r1, **r2}; res["pooled_heldout"] = table(allr, strata, "pooled held-out (both folds, every page scored by thresholds fitted on the other half)")
    n = len(allr); res["opus_share"] = sum(r["read_backend"] == "opus" for r in allr.values()) / n; res["unsure_share"] = sum(1 for r in allr.values() if r["read_fallback_reason"]) / n
    # Opus alone vs the reference (the reference is Sonnet+Opus consensus: Opus's own CER here is flattered)
    res["opus_cer_vs_reference_all200"] = st.mean(metrics.cer(opus_old[i]["text"], ref[i]) for i in ids if i in opus_old)
    # cost per 1,000 pages: Modal = GPU seconds of the Reader A run; Bedrock = real Opus USD of the capped pages scaled to the cascade's Opus share
    runs = [json.loads(l) for l in open(os.path.expanduser("~/rcr/medgemma/runs.jsonl"))]; cr = [r for r in runs if r.get("name") == "readerA_conf"]
    gpu_s = sum(r["gpu_s"] for r in cr); pages_run = sum(r["pages"] for r in cr)
    res["modal_usd_per_1000"] = round(gpu_s / pages_run * 1000 / 3600 * GPU_USD_HR, 3) if pages_run else None
    opus_pg = [r["opus_usd"] for r in allr.values() if r["read_backend"] == "opus"]
    res["opus_usd_per_opus_page"] = round(st.mean(opus_pg), 4) if opus_pg else None; res["bedrock_usd_per_1000_pages"] = round(1000 * res["opus_share"] * (st.mean(opus_pg) if opus_pg else 0), 2)
    res["opus_usd_spent_this_run"] = round(opus.usd, 4); res["opus_calls_this_run"] = opus.calls; res["thresholds_fitA"] = thrA; res["thresholds_fitB_types"] = thrB["types"]
    json.dump(res, open(f"{DIR}/proof.json", "w"), indent=1)
    print(json.dumps({k: v for k, v in res.items() if not isinstance(v, dict)}, indent=1))
    if write_thr: json.dump(thrA, open(write_thr, "w"), indent=1); print("wrote", write_thr)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["collect", "report"]); ap.add_argument("--limit", type=int); ap.add_argument("--write-thresholds"); a = ap.parse_args()
    collect(a.limit) if a.cmd == "collect" else report(a.write_thresholds)
