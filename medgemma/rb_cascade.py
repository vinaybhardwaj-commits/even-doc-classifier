"""Per-page confidence cascade: MedGemma reads first, pages it cannot vouch for go to Sonnet (printed/outside/tables) or Opus (handwriting).
  python medgemma/rb_cascade.py <val_name> <ocr_name> [hw_eval_name]
Calibration data: eval/<val_name>.val.jsonl (held-out set files, conf = exp(mean token logprob), ref = Sonnet/Opus target). Per page type pick the LOWEST threshold whose kept pages (dev half of files) have mean CER <= target
(printed_filled / outside_reports 2%, tables 10%, handwritten 3%); report on the test half, then apply the same threshold to OCR-200 (reference = adjudicated). Runaway/loop/length>3x median-target-length pages always escalate.
Cost per 1,000 pages: MedGemma 1.4 (all pages) + escalated share x (Sonnet 19.1 printed/outside, 20.7 tables; Opus 35.6 handwriting)."""
import os, sys, json, re, statistics as st
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from classifier.ocr import metrics as M
E_ = os.path.expanduser("~/rcr/readerB/eval")
TARGET = dict(printed_filled=0.02, outside_reports=0.02, tables=0.10, handwritten=0.03); BIG = dict(printed_filled=49.4, outside_reports=49.4, tables=49.4, handwritten=35.6)   # V 17 Dec 22:45: escalation target is Opus only (no Sonnet); USD per 1,000 pages measured: Opus handwritten 35.6, Opus mixed EHRC pass 49.4; MG = 1.4
def runaway(r, med_len):
    return bool(r.get("loop")) or r.get("finish") == "length" or len(r.get("text") or "") > 3 * max(300, med_len)
def pick(rows, target, field="conf"):
    """rows: (conf, cer, esc). lowest threshold with mean CER of kept (conf>=t, not esc) <= target; None if none"""
    cs = sorted({round(r[0], 4) for r in rows if r[0] is not None})
    for t in cs:
        k = [r for r in rows if r[0] is not None and r[0] >= t and not r[2]]
        if len(k) >= 10 and sum(r[1] for r in k) / len(k) <= target: return t
    return None
def main(val, ocr, hw=None):
    V = [json.loads(l) for l in open(f"{E_}/{val}.val.jsonl")]; med = {}
    for t in TARGET: med[t] = st.median([len(r["ref"]) for r in V if r["ptype"] == t] or [1500])
    for r in V: r["cer"] = M.cer(r["text"], r["ref"]); r["esc"] = runaway(r, med[r["ptype"]]); r["file"] = r["id"][:64]
    files = sorted({r["file"] for r in V}); half = {f: k % 2 for k, f in enumerate(files)}; THR = {}
    print("type | val pages | thr | dev kept% / CER | test kept% / CER | cost USD/1k blended (test)")
    for t, tg in TARGET.items():
        rows = [r for r in V if r["ptype"] == t]
        if not rows: continue
        dev = [(r["conf"], r["cer"], r["esc"]) for r in rows if half[r["file"]] == 0]; te = [(r["conf"], r["cer"], r["esc"]) for r in rows if half[r["file"]] == 1]; th = pick(dev, tg); THR[t] = th
        if th is None: print(f"{t:16s} {len(rows):4d} | not reachable (target mean CER <= {tg*100:.0f}% on kept)"); continue
        kd = [r for r in dev if r[0] is not None and r[0] >= th and not r[2]]; kt = [r for r in te if r[0] is not None and r[0] >= th and not r[2]]
        keep = len(kt) / max(1, len(te)); cer = sum(r[1] for r in kt) / max(1, len(kt))
        print(f"{t:16s} {len(rows):4d} | {th:.3f} | {len(kd)/max(1,len(dev))*100:.1f}% / {sum(r[1] for r in kd)/max(1,len(kd))*100:.2f}% | {keep*100:.1f}% / {cer*100:.2f}% | {MG + (1-keep)*BIG[t]:.1f} (big-only {BIG[t]:.1f})")
    json.dump(dict(thresholds=THR, median_len=med), open(f"{E_}/{val}.thresholds.json", "w"))
    S = json.load(open(os.path.expanduser("~/rcr/ocr_bakeoff/sample.json"))); strata = {i: k for k, v in S.items() if isinstance(v, list) for i in v}
    ref = {}
    for l in open(os.path.expanduser("~/rcr/ocr_bakeoff/out/reference.jsonl")):
        d = json.loads(l)
        if "text" in d: ref[d["id"]] = d["text"]
    O = {json.loads(l)["id"]: json.loads(l) for l in open(f"{E_}/{ocr}.text.jsonl")}
    print("OCR-200 with the same thresholds: type | n | kept% | CER mean on kept | CER mean all")
    for t, th in THR.items():
        if th is None: continue
        ids = [i for i in S[t] if i in ref and i in O]
        if not ids: continue
        kept = [i for i in ids if O[i].get("conf") is not None and O[i]["conf"] >= th and not runaway(O[i], med[t])]
        c = lambda xs: sum(M.cer(O[i]["text"], ref[i]) for i in xs) / max(1, len(xs))
        print(f"{t:16s} {len(ids):3d} | {len(kept)/len(ids)*100:.0f}% | {c(kept)*100:.2f}% | {c(ids)*100:.2f}%")
if __name__ == "__main__" and sys.argv[1] != "op95": main(*sys.argv[1:4])

def op95(ocr, hw=None, val=None, cover=0.95):
    """V ruling 17 Dec 22:40 operating point: MedGemma keeps the top `cover` of pages per type by its own confidence, the rest (5%) go to Opus.
    Threshold = the (1-cover) quantile of page confidence on the calibration pages (val rows of held-out set files; hw holdout for handwriting). Applied to OCR-200 strata (+ hw holdout 300).
    Reports: CER / field accuracy on the kept pages, and blended (escalated pages replaced by the Opus read of the same page from the bake-off, whose CER vs the adjudicated reference is its own)."""
    from classifier.ocr import score as sc
    import rb_score
    S = json.load(open(os.path.expanduser("~/rcr/ocr_bakeoff/sample.json"))); strata = {i: k for k, v in S.items() if isinstance(v, list) for i in v}
    ref = rb_score.ref_all(); O = {json.loads(l)["id"]: json.loads(l) for l in open(f"{E_}/{ocr}.text.jsonl")}; OP = rb_score.load("opus"); fr = {}
    for l in open(os.path.expanduser("~/rcr/ocr_bakeoff/out/opus.fields.jsonl")):
        d = json.loads(l)
        if "error" not in d: fr[d["id"]] = M.parse_json(d["text"]) or {}
    cal = {}
    if val:
        for l in open(f"{E_}/{val}.val.jsonl"):
            r = json.loads(l)
            if r.get("conf") is not None: cal.setdefault(r["ptype"], []).append(r["conf"])
    if hw:
        for l in open(f"{E_}/{hw}.hw.jsonl"):
            r = json.loads(l)
            if r.get("conf") is not None: cal.setdefault("handwritten", []).append(r["conf"])
    print(f"operating point: MedGemma keeps top {cover*100:.0f}% by confidence, bottom {100-cover*100:.0f}% to Opus")
    print("type | calib pages | conf threshold (5th pct) | OCR-200 n | kept % | CER med/mean kept | field acc kept | blended CER med/mean | blended field acc | MedGemma-only CER med/mean")
    for t in ("printed_filled", "outside_reports", "tables", "handwritten", "poor_scans"):
        xs = sorted(cal.get(t, []))
        if not xs: continue
        th = xs[int((1 - cover) * len(xs))]; ids = [i for i in S[t] if i in ref and i in O]
        kept = [i for i in ids if O[i].get("conf") is not None and O[i]["conf"] >= th and not runaway(O[i], 1500)]
        esc = [i for i in ids if i not in kept]
        mix = {i: (O[i] if i in kept else OP.get(i, O[i])) for i in ids}
        def stat(src, sel):
            sel = [i for i in sel if i in src]
            if not sel: return None
            res = sc.score_engine("x", ref, {i: src[i] for i in sel}, fr, {i: "A" for i in sel}).get("A")
            return res["cer_median"] * 100, res["cer"] * 100, (None if res["field_acc"] is None else res["field_acc"] * 100)
        k, b, a = stat(O, kept), stat(mix, ids), stat(O, ids)
        f = lambda x: "-" if x is None else f"{x:.1f}"
        print(f"{t:16s} | {len(xs)} | {th:.3f} | {len(ids)} | {len(kept)/max(1,len(ids))*100:.0f}% | {f(k and k[0])}/{f(k and k[1])} | {f(k and k[2])} | {f(b and b[0])}/{f(b and b[1])} | {f(b and b[2])} | {f(a and a[0])}/{f(a and a[1])}")
    if hw and cal.get("handwritten"):
        H = [json.loads(l) for l in open(f"{E_}/{hw}.hw.jsonl")]; xs = sorted(r["conf"] for r in H if r["conf"] is not None); th = xs[int((1 - cover) * len(xs))]
        keptH = [r for r in H if r["conf"] is not None and r["conf"] >= th and not runaway(r, 1500)]
        cer = lambda rows: [M.cer(r["text"], r["ref"]) for r in rows]
        print(f"hw-own-holdout 300: threshold {th:.3f}, kept {len(keptH)/len(H)*100:.0f}%, CER on kept median {st.median(cer(keptH))*100:.1f} mean {st.mean(cer(keptH))*100:.1f}; all pages median {st.median(cer(H))*100:.1f}; kept pages with CER<=3%: {sum(c<=.03 for c in cer(keptH))/len(keptH)*100:.0f}%; Opus on the 5% (CER ~1% assumed vs adjudicated)")
if __name__ == "__main__" and sys.argv[1] == "op95": op95(*sys.argv[2:5])
