"""400-page stratified sample: all 200 blind-key pages (truth = key) + 200 more across our L1 classes (truth = final label)."""
import json, random, collections, os
from .common import *

def build(seed=11, n_extra=200):
    f2l = form2l1(); fin = final_labels(); key = blind_key(); rnd = random.Random(seed)
    out = {i: dict(form=f, l1=f2l[f], truth_src="blind_key", final_form=fin.get(i)) for i, f in key.items()}
    pool = collections.defaultdict(list)
    for i, f in fin.items():
        if i not in key: pool[f2l[f]].append(i)
    for v in pool.values(): rnd.shuffle(v)
    have = collections.Counter(v["l1"] for v in out.values())
    def extras(T): return {c: min(len(pool[c]), max(0, T - have[c])) for c in pool}
    T = 0
    while sum(extras(T + 1).values()) <= n_extra: T += 1
    take = extras(T); chosen = {c: pool[c][:n] for c, n in take.items()}
    rest = [i for c in pool for i in pool[c][take[c]:]]; rnd.shuffle(rest)
    need = n_extra - sum(len(v) for v in chosen.values())
    for i in rest[:need]: chosen[f2l[fin[i]]].append(i)
    for c, ids in chosen.items():
        for i in ids: out[i] = dict(form=fin[i], l1=c, truth_src="final", final_form=fin[i])
    return out

if __name__ == "__main__":
    s = build(); os.makedirs(WORK, exist_ok=True); json.dump(s, open(f"{WORK}/sample.json", "w"))
    print(len(s), collections.Counter(v["truth_src"] for v in s.values()), sorted(collections.Counter(v["l1"] for v in s.values()).items(), key=lambda x: -x[1]))
