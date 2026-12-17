"""Reader A set = R12 Kannada train rows + R11 handwriting train rows (both final sets already on the Modal volume, replay of r7 included), deduped, minus every holdout file.
  python medgemma/build_readera.py <r11.train.jsonl> <r12.train.jsonl>  -> ~/rcr/readerA/{train.jsonl,val.jsonl,manifest.json}  (no images are copied: rows point at ../../r11/imgs, ../../r12/imgs and the older rounds' dirs, same depth as before)
Then: modal volume put mrd-medgemma-data ~/rcr/readerA readerA ; modal run medgemma/mrd_readera.py::verify
Guards: cycle.exclusion on the FINAL rows (hard assert); R11 hw-own-holdout files + R12 kn-own-holdout files removed from every source; ids/targets deduped; no single-model reads (r11 rows are Opus reads, r12 'own' are Opus reads, replay rows are r7's)."""
import os, sys, json, random, hashlib, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from cycle import exclusion as X
R = os.path.expanduser("~/rcr"); OUT = R + "/readerA"; rnd = random.Random(1313)
CAP = dict(synth=1000, replay_ehrc=1500, replay_ehbr=450, replay_v3x=450, kn=300, ehrc=1000, ehbr=400)   # keep the H100 bill under the USD 40 round cap (estimate in REPORT)
L = lambda p: [json.loads(l) for l in open(p)]
def main(p11, p12):
    r11, r12 = L(p11), L(p12); ex = X.load()
    ho = L(R + "/r11/set/holdout.jsonl") + L(R + "/medgemma/r12/own_holdout.jsonl"); hfiles = {r["file"] for r in ho}; hids = {r["id"] for r in ho}
    for r in r11:
        if not r["image"].startswith(".."): r["image"] = "../../r11/imgs/" + r["image"]; r["from"] = "r11"
        else: r["from"] = "r11"
    for r in r12:
        if not r["image"].startswith(".."): r["image"] = "../../r12/imgs/" + r["image"]
        r["from"] = "r12"; r["source"] = {"own": "own_kn"}.get(r["source"], r["source"])
    for r in r11:
        if r["source"] == "opus-hw": r["source"] = "hw"
    allr, seen, drop = [], set(), collections.Counter()
    for r in r12 + r11:                               # r12 first: its own-scan rows win a duplicate
        base = r["id"].split("_r")[0].replace("_plain", "")
        if r["file"] in hfiles or base in hids or r["id"] in hids: drop["holdout_file"] += 1; continue
        if ex.hit(r): drop["exclusion_list"] += 1; continue
        k = (r["id"], hashlib.md5(r["target"].encode()).hexdigest())
        if k in seen: drop["duplicate"] += 1; continue
        seen.add(k); allr.append(r)
    by = collections.defaultdict(list)
    for r in allr: by[r["source"]].append(r)
    keep = []
    for s, v in by.items():
        rnd.shuffle(v)
        n = CAP.get(s, len(v))
        if len(v) > n: drop["subsampled_" + s] += len(v) - n
        keep += v[:n]
    # validation: 40 replay files (same idea as r12)
    files = sorted({r["file"] for r in keep if r["source"].startswith("replay") or r["source"] in ("ehrc", "ehbr", "kn")}); rnd.shuffle(files); vf = set(files[:40])
    va = [r for r in keep if r["file"] in vf and r["source"] != "hw" and r["source"] != "own_kn"]; tr = [r for r in keep if r not in va]
    rnd.shuffle(tr)
    for r in tr + va: r.pop("from", None)
    os.makedirs(OUT, exist_ok=True); X.assert_clean(tr + va, ex, "reader A set")
    n = X.write_jsonl(OUT + "/train.jsonl", tr, ex, "reader A train"); X.write_jsonl(OUT + "/val.jsonl", va, ex, "reader A val")
    man = dict(train=len(tr), val=len(va), by_source=dict(collections.Counter(r["source"] for r in tr)), dropped=dict(drop), caps=CAP, holdout_files=len(hfiles),
               exclusion_hits=0, train_files=len({r["file"] for r in tr}), ids_in_holdout=len({r["id"] for r in tr} & hids),
               sha256_train=hashlib.sha256(open(OUT + "/train.jsonl", "rb").read()).hexdigest())
    json.dump(man, open(OUT + "/manifest.json", "w"), indent=1); print(json.dumps(man))
if __name__ == "__main__": main(*sys.argv[1:3])
