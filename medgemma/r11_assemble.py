"""R11 training set = HW read rows (Opus reads, set/train.jsonl) + replay of r7 rows so form/blank/identity do not regress (3,000 page-model rows + 600 plain read rows, sampled from r7/train.jsonl,
files of hw-own-holdout and bake-off removed, hard exclusion assert on everything). Output ~/rcr/r11/up/{train.jsonl,imgs/} -> `modal volume put mrd-medgemma-data` as r11/ (replay rows keep their ../../rN/imgs paths).
  python medgemma/r11_assemble.py [r7_train.jsonl]"""
import os, sys, json, random, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from cycle import exclusion as X
O = os.path.expanduser("~/rcr/r11"); UP = f"{O}/up"; os.makedirs(f"{UP}/imgs", exist_ok=True); rnd = random.Random(11)
ex = X.load(); hw = [json.loads(l) for l in open(f"{O}/set/train.jsonl")]; ho = [json.loads(l) for l in open(f"{O}/set/holdout.jsonl")]
bad_files = {r["file"] for r in ho}
r7 = [json.loads(l) for l in open(sys.argv[1] if len(sys.argv) > 1 else "/home/eta/rcr/r11/r7_train.jsonl")]
r7 = [r for r in r7 if r["file"] not in bad_files and not ex.hit(r["id"])]
page = [r for r in r7 if r["system"].startswith("You are the page model")]; plain = [r for r in r7 if r["system"].startswith("You are a document OCR engine")]
rnd.shuffle(page); rnd.shuffle(plain)
rows = [dict(image=r["image"], id=r["id"], file=r["file"], system=r["system"], user=r["user"], target=r["target"], source="opus-hw", stratum=r["form"]) for r in hw] + page[:3000] + plain[:600]
rnd.shuffle(rows)
for r in hw: shutil.copy(f"{O}/set/imgs/{r['image']}", f"{UP}/imgs/{r['image']}")
n = X.write_jsonl(f"{UP}/train.jsonl", rows, ex, "R11 train")
print("rows", n, "hw", len(hw), "replay page", min(3000, len(page)), "plain", min(600, len(plain)), "holdout files kept out", len(bad_files))
