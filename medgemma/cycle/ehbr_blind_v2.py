"""Propose a NEW clean EHBR blind set (200 pages) because the old blind_x set leaked into r5/r6/r7 training (70 of 200 in r7, 144 in r6).
Clean = the page's FILE has no page in any r5/r6/r7 training/val render list and is not in the exclusion list (file-level, stronger than page-level). At most 1 page per file.
Stratified by form type (pipeline label, used ONLY for sampling): untitled pages (decided_by not title_rule*) over-sampled to UNTITLED_FRAC; within each half the quota is spread over form codes by sqrt(available), at least 1 per code where possible.
Outputs (not in git; ids are file hashes): ~/rcr/medgemma/exclusion/ehbr_blind_v2_pages.txt (sorted page ids; picked up by cycle.exclusion), ehbr_blind_v2_strata.json (counts), ehbr_blind_v2_order.json (shuffled opaque ids q001.. -> page id, for the labelling lane only).
usage: python -m cycle.ehbr_blind_v2 [--n 200] [--untitled-frac 0.45] [--seed 20261213] [--src X]"""
import argparse, collections, json, math, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import exclusion as X
RCR = X.RCR
def trained_pages(rcr=RCR, rounds=(5, 6, 7)):
    t = set()
    for r in rounds:
        p = f"{rcr}/medgemma/r{r}/render_list.txt"
        if os.path.exists(p): t |= {l.strip() for l in open(p) if l.strip()}
    return t
def alloc(avail, quota):
    """quota split over strata by sqrt(available), min 1 per non-empty stratum (largest-remainder), never above availability"""
    keys = [k for k, v in avail.items() if v > 0]; q = {k: 0 for k in avail}
    if not keys or quota <= 0: return q
    for k in sorted(keys, key=lambda k: avail[k])[:quota]: q[k] = 1
    left = quota - sum(q.values()); w = {k: math.sqrt(avail[k]) for k in keys}
    while left > 0:
        room = [k for k in keys if q[k] < avail[k]]
        if not room: break
        tot = sum(w[k] for k in room); tgt = {k: left * w[k] / tot for k in room}; add = 0
        for k in sorted(room, key=lambda k: -(tgt[k] - int(tgt[k]))):
            a = min(int(tgt[k]), avail[k] - q[k]); q[k] += a; add += a
        if add == 0:
            k = max(room, key=lambda k: tgt[k] - q[k]); q[k] += 1; add = 1
        left -= add
    return q
def propose(manifest, trained, ex, n=200, untitled_frac=0.45, seed=20261213, src="X"):
    rnd = random.Random(seed); trf = {X.sha(i) for i in trained}
    pool = [d for d in manifest if d["src"] == src and d["key"] not in trained and d["sha"] not in trf and not ex.hit(d["key"])]
    by_file = collections.defaultdict(list)
    for d in pool: by_file[d["sha"]].append(d)
    one = []                                     # one page per file; prefer an untitled page when the file has one (rare, so keep them)
    for f in sorted(by_file):
        v = by_file[f]; rnd.shuffle(v); v.sort(key=lambda d: str(d["decided_by"]).startswith("title_rule")); one.append(v[0])
    unt = lambda d: not str(d["decided_by"]).startswith("title_rule")
    half = {True: [d for d in one if unt(d)], False: [d for d in one if not unt(d)]}
    nu = min(len(half[True]), round(n * untitled_frac)); quota = {True: nu, False: n - nu}; picked = []
    for u in (True, False):
        g = collections.defaultdict(list)
        for d in half[u]: g[d["form_code"]].append(d)
        q = alloc({k: len(v) for k, v in g.items()}, quota[u])
        for k, v in g.items(): rnd.shuffle(v); picked += v[:q[k]]
    if len(picked) < n:                          # shortfall (a stratum smaller than its quota): fill from the remaining pool
        have = {d["key"] for d in picked}; rest = [d for d in one if d["key"] not in have]; rnd.shuffle(rest); picked += rest[:n - len(picked)]
    picked = picked[:n]
    S = dict(n=len(picked), pool_pages=len(pool), pool_files=len(by_file), untitled=sum(map(unt, picked)), titled=sum(not unt(d) for d in picked), form_codes=len({d["form_code"] for d in picked}),
             files=len({d["sha"] for d in picked}), by_form=dict(sorted(collections.Counter(d["form_code"] for d in picked).items(), key=lambda kv: -kv[1])),
             by_family=dict(collections.Counter(d.get("family") for d in picked)), by_decided_by=dict(collections.Counter(d["decided_by"] for d in picked)),
             overlap_with_trained=sum(d["key"] in trained or d["sha"] in trf for d in picked), overlap_with_exclusion=len(ex.hits([d["key"] for d in picked])))
    return picked, S
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--n", type=int, default=200); ap.add_argument("--untitled-frac", type=float, default=0.45); ap.add_argument("--seed", type=int, default=20261213); ap.add_argument("--src", default="X"); a = ap.parse_args()
    ex = X.build(RCR, write=False)   # the list WITHOUT v2 itself (a re-run must not exclude its own previous proposal)
    ex.pages -= set(open(f"{RCR}/medgemma/exclusion/ehbr_blind_v2_pages.txt").read().split()) if os.path.exists(f"{RCR}/medgemma/exclusion/ehbr_blind_v2_pages.txt") else set()
    m = list(__import__("cycle.common", fromlist=["J"]).J(f"{RCR}/student/data/manifest.jsonl")); picked, S = propose(m, trained_pages(), ex, a.n, a.untitled_frac, a.seed, a.src)
    d = f"{RCR}/medgemma/exclusion"; os.makedirs(d, exist_ok=True); ids = sorted(x["key"] for x in picked)
    open(f"{d}/ehbr_blind_v2_pages.txt", "w").write("\n".join(ids) + "\n"); json.dump(S, open(f"{d}/ehbr_blind_v2_strata.json", "w"), indent=1)
    order = ids[:]; random.Random(a.seed + 1).shuffle(order); json.dump({f"q{k + 1:03d}": i for k, i in enumerate(order)}, open(f"{d}/ehbr_blind_v2_order.json", "w"))
    X.build(RCR); print(json.dumps({k: v for k, v in S.items() if k not in ("by_form",)})); print("by_form:", S["by_form"])
