"""R11 eval: handwritten CER on hw-own-holdout and the OCR-200 handwritten subset, with / without vocabulary snap, plus per-line confidence (risk-coverage).
  python medgemma/r11_eval.py run   <name> <model_key> [n_holdout=300]     -> ~/rcr/r11/eval/<name>.jsonl  (text, lines with confidences)
  python medgemma/r11_eval.py score <name> [<name2> ...]                    -> numbers
Confidence per line = exp(mean token logprob) over the line's tokens (and min-token variant). Threshold is chosen on the file-even half of the holdout, reported on the odd half.
Threshold rule: the lowest threshold whose KEPT lines have character error <= 3% (also 5% and 10% reported) (kept share = lines MedGemma keeps; the rest go to Opus). Lines are aligned to the reference by best fuzzy match; an unmatched line counts as fully wrong."""
import os, sys, json, io, math, random, statistics as st
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image
from rapidfuzz import process, fuzz
from rapidfuzz.distance import Levenshtein
from classifier.ocr import metrics as M
from classifier.ocr.engines import TRANSCRIBE_PROMPT
O = os.path.expanduser("~/rcr/r11"); E = f"{O}/eval"; os.makedirs(E, exist_ok=True)
def holdout_pages(n):
    R = [json.loads(l) for l in open(f"{O}/set/holdout.jsonl")]
    S = json.load(open(f"{O}/sample.json")); sample = {r["id"] for r in S["hw"]}
    pass
    random.Random(5).shuffle(R); return R[:n]
def ocr_hw():
    ref = {}
    for l in open(os.path.expanduser("~/rcr/ocr_bakeoff/out/reference.jsonl")):
        d = json.loads(l)
        if "text" in d: ref[d["id"]] = d["text"]
    ids = json.load(open(os.path.expanduser("~/rcr/ocr_bakeoff/sample.json")))["handwritten"]
    return [(i, ref[i]) for i in ids if i in ref]
def lines_conf(res):
    """-> [(line, conf_mean, conf_min)] from per-token logprobs; None when the text was re-generated (loop retry) and the token stream no longer matches"""
    if res.get("retried") or not res.get("tok_lps"): return None
    L, cur, lps = [], "", []
    for tok, lp, _ in res["tok_lps"]:
        tok = tok or ""; lp = lp if lp is not None else -9.0
        parts = tok.split("\n")
        for j, p in enumerate(parts):
            if j > 0: L.append((cur, lps)); cur, lps = "", []
            cur += p
            if p or len(parts) == 1: lps.append(lp)
    L.append((cur, lps))
    return [(t, math.exp(sum(l) / len(l)) if l else 0.0, math.exp(min(l)) if l else 0.0) for t, l in L if t.strip()]
def run(name, key, n):
    import modal
    rd = modal.Cls.from_name("mrd-medgemma", "ReaderA100")(key=key)
    items = []
    for r in holdout_pages(n): items.append(dict(id="H:" + r["id"], system=TRANSCRIBE_PROMPT, user="Process this page.", jpegs=[open(f"{O}/set/imgs/{r['image']}", "rb").read()]))
    from classifier.ocr import common as oc
    for i, _ in ocr_hw(): items.append(dict(id="O:" + i, system=TRANSCRIBE_PROMPT, user="Process this page.", jpegs=[oc.page_jpeg(i)]))
    out, wall = [], 0.0
    for s in range(0, len(items), 24):
        r = rd.run_batch.remote(items[s:s + 24], max_tokens=3000, loop_guard=True, logprobs=1); wall += r["wall_s"]
        for x in r["results"]: out.append(dict(id=x["id"], text=x["text"], lines=lines_conf(x), finish=x["finish"], out_tok=x["out_tok"]))
        print(name, len(out), "/", len(items), flush=True)
    with open(f"{E}/{name}.jsonl", "w") as f:
        for x in out: f.write(json.dumps(x, ensure_ascii=False) + "\n")
    print("pages/h", round(len(items) / wall * 3600))
def drug_names(row):
    out = []
    for m in (row.get("drugs") or []):
        n = m.get("name") if isinstance(m, dict) else m
        if isinstance(n, str) and len(n.strip()) > 2: out.append(M.norm(n))
    return out
def line_errs(lines, ref):
    RL = [l.strip() for l in ref.split("\n") if l.strip()]; out = []
    for t, cm, cn in lines:
        b = process.extractOne(t.strip(), RL, scorer=fuzz.ratio, score_cutoff=40) if RL else None
        rl = b[0] if b else None
        out.append((cm, cn, Levenshtein.distance(M.norm(t), M.norm(rl)) if rl else len(M.norm(t)), max(1, len(M.norm(rl))) if rl else max(1, len(M.norm(t)))))
    return out
def risk_cov(rows, field):
    """rows: (cm, cn, err, len). -> sorted list of (threshold, kept_share, kept_cer)"""
    ths = sorted({round(r[field], 3) for r in rows}); res = []
    for t in ths:
        k = [r for r in rows if r[field] >= t]
        if k: res.append((t, len(k) / len(rows), sum(r[2] for r in k) / sum(r[3] for r in k)))
    return res
def pick(rc, target=0.03):
    ok = [x for x in rc if x[2] <= target]; return min(ok, key=lambda x: x[0]) if ok else None
def score(names):
    from vocab_snap import Snapper
    sn = Snapper(); H = {r["id"]: r for r in map(json.loads, open(f"{O}/set/holdout.jsonl"))}; OC = dict(ocr_hw())
    for name in names:
        out = {x["id"]: x for x in map(json.loads, open(f"{E}/{name}.jsonl"))}
        res = {}
        for tag, refs in (("holdout", {i[2:]: H[i[2:]]["target"] for i in out if i.startswith("H:")}), ("ocr200hw", {i[2:]: OC[i[2:]] for i in out if i.startswith("O:")})):
            pre = "H:" if tag == "holdout" else "O:"; a, b, snaps, good, bad = [], [], 0, 0, 0
            for i, ref in refs.items():
                t = out[pre + i]["text"]; t2, ch = sn.snap(t); a.append(M.cer(t, ref)); b.append(M.cer(t2, ref)); snaps += len(ch)
                for c in ch:
                    inref = lambda w: w.lower() in M.norm(ref)
                    good += inref(c["dst"]) and not inref(c["src"]); bad += inref(c["src"]) and not inref(c["dst"])
                if tag == "holdout" and ch: open(f"{E}/{name}.snaplog.jsonl", "a").write(json.dumps(dict(id=i, changes=ch)) + "\n")
            res[tag] = (len(a), st.median(a) * 100, st.median(b) * 100, st.mean(a) * 100, st.mean(b) * 100, snaps, good, bad)
        print(name); 
        for tag, v in res.items(): print(f"  {tag:9s} n={v[0]} CER med {v[1]:.1f} -> snap {v[2]:.1f} | mean {v[3]:.1f} -> {v[4]:.1f} | snaps {v[5]} fixes {v[6]} harms {v[7]}")
        rows = {0: [], 1: []}; fl = {f: k % 2 for k, f in enumerate(sorted({i[2:66] for i in out if i.startswith('H:')}))}   # alternate sorted files: balanced dev/test halves
        for i, x in out.items():
            if i.startswith("H:") and x["lines"]:
                f = fl[i[2:66]]; rows[f] += line_errs(x["lines"], H[i[2:]]["target"])
        for fld, nm in ((0, "mean-prob"), (1, "min-prob")):
            for tgt in (0.03, 0.05, 0.10):
                p = pick(risk_cov(rows[0], fld), tgt)
                if not p: print(f"  conf[{nm}] target CER<={tgt*100:.0f}%: not reachable on dev half"); continue
                te = [r for r in rows[1] if r[fld] >= p[0]]
                print(f"  conf[{nm}] target CER<={tgt*100:.0f}% thr {p[0]:.3f}: dev kept {p[1]*100:.1f}% @ {p[2]*100:.2f}% | test kept {len(te)/max(1,len(rows[1]))*100:.1f}% @ CER {sum(r[2] for r in te)/max(1,sum(r[3] for r in te))*100:.2f}%  (lines dev {len(rows[0])} test {len(rows[1])})")
if __name__ == "__main__":
    a = sys.argv
    run(a[2], a[3], int(a[4]) if len(a) > 4 else 300) if a[1] == "run" else score(a[2:])
