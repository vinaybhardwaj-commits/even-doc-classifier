"""Reader B scoring runs.
  python medgemma/rb_eval.py ocr <name> <model_key>     # OCR-200 (all strata) with the plain transcription prompt + per-page confidence -> ~/rcr/readerB/eval/<name>.text.jsonl (+ .conf.jsonl)
  python medgemma/rb_eval.py val <name> <model_key>     # the set's val rows (held-out files; printed/outside/tables) with confidence -> eval/<name>.val.jsonl (calibration of the per-type threshold)
  python medgemma/rb_eval.py score <name> [<name>...]   # OCR-200 strata: CER med/mean, field acc, row layout, table cell acc
Per-page confidence = exp(mean token logprob); also min-line confidence. Runaway: loopguard.detect OR output longer than 3x the per-type median target length."""
import os, sys, json, re, math, time, statistics as st
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from classifier.ocr import common as oc, bench as ob
from classifier.ocr.engines import TRANSCRIBE_PROMPT
E_ = os.path.expanduser("~/rcr/readerB/eval"); os.makedirs(E_, exist_ok=True)
def conf(x):
    lp = [t[1] for t in (x.get("tok_lps") or []) if t[1] is not None]
    if not lp: return None, None
    return math.exp(sum(lp) / len(lp)), math.exp(min(lp))
def drive(rd, items, name, mt=6000):
    out, wall = [], 0.0
    for s in range(0, len(items), 24):
        r = rd.run_batch.remote(items[s:s + 24], max_tokens=mt, loop_guard=True, logprobs=1); wall += r["wall_s"]
        for x in r["results"]:
            c, m = conf(x); out.append(dict(id=x["id"], text=x["text"], finish=x["finish"], in_tok=x["in_tok"], out_tok=x["out_tok"], latency_s=r["wall_s"] / r["n"], conf=c, conf_min=m, loop=x.get("loop"), retried=x.get("retried")))
        print(name, len(out), "/", len(items), flush=True)
    open(os.path.expanduser("~/rcr/readerB/runs.jsonl"), "a").write(json.dumps(dict(name=name, n=len(items), gpu_s=wall, usd=wall / 3600 * 2.5, ts=time.time())) + "\n"); return out
def run_ocr(name, key):
    import modal
    rd = modal.Cls.from_name("mrd-medgemma", "ReaderA100")(key=key)
    S = json.load(open(f"{oc.WORK}/sample.json")); items = []
    for i, k in ob.sample_ids(f"{oc.WORK}/sample.json"): items.append(dict(id=i, system=TRANSCRIBE_PROMPT, user="Process this page.", jpegs=[oc.page_jpeg(i)]))
    out = drive(rd, items, name)
    with open(f"{E_}/{name}.text.jsonl", "w") as f:
        for r in out: f.write(json.dumps({k: r[k] for k in ("id", "text", "in_tok", "out_tok", "latency_s", "finish", "conf", "conf_min", "loop")}, ensure_ascii=False) + "\n")
def run_val(name, key):
    import modal
    rd = modal.Cls.from_name("mrd-medgemma", "ReaderA100")(key=key); R = os.path.expanduser("~/rcr/readerB"); items = []; ref = {}
    for l in open(f"{R}/set/val.jsonl"):
        r = json.loads(l)
        if r["ptype"] not in ("printed_filled", "outside_reports", "tables", "handwritten"): continue
        p = os.path.normpath(f"{R}/set/imgs/{r['image']}") if r["image"].startswith("..") else f"{R}/imgs/{r['image']}"
        if r["image"].startswith("../../r11"): p = f"{os.path.expanduser('~/rcr')}/r11/set/imgs/{os.path.basename(r['image'])}"
        if not os.path.exists(p): continue
        items.append(dict(id=r["id"], system=TRANSCRIBE_PROMPT, user="Process this page.", jpegs=[open(p, "rb").read()])); ref[r["id"]] = (r["target"], r["ptype"])
    out = drive(rd, items, name)
    with open(f"{E_}/{name}.val.jsonl", "w") as f:
        for r in out: r["ref"], r["ptype"] = ref[r["id"]]; f.write(json.dumps({k: r.get(k) for k in ("id", "text", "ref", "ptype", "finish", "out_tok", "conf", "conf_min", "loop")}, ensure_ascii=False) + "\n")
def run_hw(name, key):
    """hw-own-holdout 300 (R11 holdout selection) with page confidence -> eval/<name>.hw.jsonl"""
    import modal, rb_p1
    rd = modal.Cls.from_name("mrd-medgemma", "ReaderA100")(key=key); items = []; ref = {}
    for r in rb_p1.holdout300():
        items.append(dict(id=r["id"], system=TRANSCRIBE_PROMPT, user="Process this page.", jpegs=[open(os.path.expanduser(f"~/rcr/r11/set/imgs/{r['image']}"), "rb").read()])); ref[r["id"]] = r["target"]
    out = drive(rd, items, name, 3000)
    with open(f"{E_}/{name}.hw.jsonl", "w") as f:
        for r in out: r["ref"] = ref[r["id"]]; r["ptype"] = "handwritten"; f.write(json.dumps({k: r.get(k) for k in ("id", "text", "ref", "ptype", "finish", "out_tok", "conf", "conf_min", "loop")}, ensure_ascii=False) + "\n")
def score(names):
    from classifier.ocr import score as sc, reference
    import rb_score
    ref = rb_score.ref_all(); S = json.load(open(f"{oc.WORK}/sample.json")); strata = {i: k for k, v in S.items() if isinstance(v, list) for i in v}
    from classifier.ocr import metrics as rb_score_m
    fr = {}
    p = f"{oc.WORK}/out/opus.fields.jsonl"
    if os.path.exists(p):
        for l in open(p):
            d = json.loads(l)
            if "error" not in d: fr[d["id"]] = rb_score_m.parse_json(d["text"]) or {}
    for n in names:
        txt = rb_score.load(n if os.path.exists(n) else (f"{E_}/{n}.text.jsonl" if os.path.exists(f"{E_}/{n}.text.jsonl") else n))
        res = sc.score_engine(n, ref, txt, fr, strata)
        for k in ("printed_filled", "outside_reports", "tables", "handwritten", "poor_scans", "kannada", "ALL"):
            v = res.get(k)
            if v: print(f"{n[:22]:22s} {k:16s} n={v['n']:3d} CER med {v['cer_median']*100:5.1f} mean {v['cer']*100:6.1f} >50% {v['cer_over50']*100:4.1f}% field acc {('-' if v['field_acc'] is None else format(v['field_acc']*100,'.1f'))} layout {('-' if v['layout'] is None else format(v['layout']*100,'.1f'))}")
        rb_score.tab([n if os.path.exists(n) else (f"{E_}/{n}.text.jsonl" if os.path.exists(f"{E_}/{n}.text.jsonl") else n)])
if __name__ == "__main__":
    a = sys.argv; {"ocr": lambda: run_ocr(a[2], a[3]), "val": lambda: run_val(a[2], a[3]), "hw": lambda: run_hw(a[2], a[3]), "score": lambda: score(a[2:])}[a[1]]()
