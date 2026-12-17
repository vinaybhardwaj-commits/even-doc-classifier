"""P1 measure-only path (no training): run the best existing adapter (7-26b) over backlog pages the adapter never trained on, score each page type against independent labels.
Writes NO training rows: outputs are per-page predictions + a scores table only. Pages of the fixed keys may be in the pool (measuring is allowed); nothing here feeds a train set.

  pool    : page images on the Modal data volume (r6/imgs, real pages) minus every id of the r7 train/val sets  -> held-out backlog pool
  labels  : verified (title_rule) when present, else the pipeline/panel label (reported separately; "vs pipeline" is agreement, not truth)
  score   : per hospital, per form code and per family: n, acc-when-answered, UNSURE rate, blank agreement; verdict vs the paid model on that type (rule in docs/medgemma/ROUND-PLAN.md: within 1 point)
  estimate: GPU-hours and USD for N pages from measured seconds per page (round-7 blind run: 1,361 GPU s for 600 pages on A100-80GB)

usage: python -m cycle.p1 pool --imgs imgs.txt --train v_train.jsonl --val v_val.jsonl --out pool.txt
       python -m cycle.p1 estimate --pages N [--rounds-pages M]
       python -m cycle.p1 dryrun --pool pool.txt --pipeline p.jsonl [..] --verified verified_form.jsonl --n 50     (CPU only: builds the shards, the labels and the scoring on stand-in predictions, no model call)
       python -m cycle.p1 score --pred p1_pred.jsonl --pipeline p.jsonl [..] --verified verified_form.jsonl --out-md P1-SCORES.md"""
import argparse, collections, json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C, exclusion as XL
S_PER_PAGE = 1361 / 600           # measured, A100-80GB, page_v1 read with transcription, guided
USD_PER_GPU_S = 2.50 / 3600       # Modal A100-80GB list price used by every earlier report (no discount)
COLD_S = 300                      # model load per container (measured ~4-6 min)
BLANK = "BLANK_OR_STRUCK_THROUGH"
def estimate(pages, shard=600, parallel=8):
    n_shards = -(-pages // shard); gpu_s = pages * S_PER_PAGE + n_shards * COLD_S
    return dict(pages=pages, shards=n_shards, gpu_hours=round(gpu_s / 3600, 1), usd=round(gpu_s * USD_PER_GPU_S, 1), wall_hours_at_parallel=round(gpu_s / parallel / 3600, 1), parallel=parallel)
def pool(img_ids, train_ids, val_ids):
    return sorted(i for i in img_ids if len(i) > 60 and i not in train_ids and i not in val_ids)
def full_id(i):
    """pipeline short id sha16_N -> not resolvable alone; full ids pass through"""
    return i if len(i) > 60 else None
def load_pipeline(files):
    """-> {full_id: {form_code, decided_by}}; short ids (sha16_page) are expanded via the sha256+page fields"""
    out = {}
    for f in files:
        for r in C.J(f):
            i = r.get("id") or r.get("page_id")
            if r.get("sha256") and r.get("page") is not None and isinstance(r["page"], int): i = f"{r['sha256']}_{r['page']:04d}"
            if i and len(i) > 60 and r.get("form_code"): out[i] = dict(form_code=r["form_code"], decided_by=r.get("decided_by"), hospital=r.get("hospital") or r.get("src"), family=r.get("family"), blank=r.get("blank"))
    return out
def hospital_of(i, meta):
    h = (meta or {}).get("hospital")
    return h or "unknown"
def score(pred, pipeline, verified, family=None):
    """pred {id: {form_code, blank}} -> rows per slice. reference = verified when the page has one, else the pipeline label"""
    acc = collections.defaultdict(collections.Counter)
    for i, p in pred.items():
        fc = p.get("form_code"); ans = fc not in (None, "UNSURE")
        ref, kind = (verified[i]["form_code"], "verified") if i in verified else ((pipeline[i]["form_code"], "pipeline") if i in pipeline else (None, None))
        meta = pipeline.get(i) or verified.get(i) or {}
        for s in ("all", "hospital:" + hospital_of(i, meta), "type:" + str(ref)):
            if ref is None and s.startswith("type:"): continue
            c = acc[s]; c["n"] += 1; c["answered"] += ans
            if kind: c[kind + "_n"] += 1; c[kind + "_answered"] += ans; c[kind + "_correct"] += ans and fc == ref
            c["pred_blank"] += (fc == BLANK or p.get("blank") is True)
    rows = []
    for s, c in acc.items():
        rows.append(dict(slice=s, n=c["n"], unsure=round(1 - c["answered"] / c["n"], 4), verified_n=c["verified_n"], verified_acc=(round(c["verified_correct"] / c["verified_answered"], 4) if c["verified_answered"] else None),
                         pipeline_n=c["pipeline_n"], pipeline_agree=(round(c["pipeline_correct"] / c["pipeline_answered"], 4) if c["pipeline_answered"] else None), pred_blank=c["pred_blank"]))
    return sorted(rows, key=lambda r: (not r["slice"].startswith(("all", "hospital")), -r["n"]))
def write_md(rows, path, header):
    L = [header, "", "| slice (hospital / page type) | pages | acc when answered vs verified (n) | agreement with pipeline label (n) | UNSURE | predicted blank |", "|---|---|---|---|---|---|"]
    f = lambda v: "-" if v is None else f"{100 * v:.1f}%"
    for r in rows: L.append(f"| {r['slice']} | {r['n']} | {f(r['verified_acc'])} ({r['verified_n']}) | {f(r['pipeline_agree'])} ({r['pipeline_n']}) | {f(r['unsure'])} | {r['pred_blank']} |")
    open(path, "w").write("\n".join(L) + "\n")
def main(argv=None):
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    a1 = sp.add_parser("pool"); a1.add_argument("--imgs", required=True); a1.add_argument("--train", required=True); a1.add_argument("--val", required=True); a1.add_argument("--out", required=True)
    a2 = sp.add_parser("estimate"); a2.add_argument("--pages", type=int, required=True)
    a3 = sp.add_parser("dryrun"); a3.add_argument("--pool", required=True); a3.add_argument("--pipeline", nargs="+", required=True); a3.add_argument("--verified"); a3.add_argument("--n", type=int, default=50)
    a4 = sp.add_parser("score"); a4.add_argument("--pred", required=True); a4.add_argument("--pipeline", nargs="+", required=True); a4.add_argument("--verified"); a4.add_argument("--out-md", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "pool":
        ids = {l.strip().split("/")[-1][:-4] for l in open(a.imgs) if l.strip().endswith(".jpg")}
        tr = {r["id"] for r in C.J(a.train)}; va = {r["id"] for r in C.J(a.val)}; P = pool(ids, tr, va)
        open(a.out, "w").write("\n".join(P) + "\n"); print(json.dumps(dict(images=len(ids), train=len(tr), val=len(va), pool=len(P), **estimate(len(P)))))
    elif a.cmd == "estimate": print(json.dumps(estimate(a.pages)))
    elif a.cmd == "dryrun":
        P = [l.strip() for l in open(a.pool) if l.strip()]; random.Random(0).shuffle(P); P = P[:a.n]
        pipe = load_pipeline(a.pipeline); ver = {r["id"]: r for r in C.J(a.verified)} if a.verified else {}
        X = XL.load(); key_pages = [i for i in P if X.hit(i)]
        stand_in = {i: dict(form_code=pipe[i]["form_code"] if i in pipe else "UNSURE", blank=False) for i in P}     # NOT model output: exercises the scoring path only
        rows = score(stand_in, pipe, ver)
        print(json.dumps(dict(pages=len(P), with_pipeline_label=sum(i in pipe for i in P), with_verified_label=sum(i in ver for i in P), key_pages_in_sample=len(key_pages), score_rows=len(rows), gpu_called=False)))
    else:
        pred = {r["id"]: r for r in C.J(a.pred)}; pipe = load_pipeline(a.pipeline); ver = {r["id"]: r for r in C.J(a.verified)} if a.verified else {}
        rows = score(pred, pipe, ver); write_md(rows, a.out_md, f"# P1 scores (7-26b, measurement only; {len(pred)} held-out backlog pages)"); print(json.dumps(rows[0]))
if __name__ == "__main__": main()
