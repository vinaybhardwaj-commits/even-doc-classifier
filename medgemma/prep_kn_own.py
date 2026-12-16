"""Build the kn-own-holdout eval dir (same layout as ~/rcr/kn100: reference.json + pages/<id>.png) from the volume's /r12/imgs and ~/rcr/medgemma/r12/own_holdout.jsonl.
python medgemma/prep_kn_own.py   (fetches the holdout images with `modal volume get`; r7_unseen.json lists the pages whose file r7 never trained on)
Eval: KN_DIR=~/rcr/kn_own_holdout python medgemma/run_r7a.py <name> <model_key> <gpu> kn100"""
import os, sys, json, subprocess, io
from PIL import Image
R = os.path.expanduser("~/rcr"); D = R + "/kn_own_holdout"; os.makedirs(D + "/pages", exist_ok=True)
rows = [json.loads(l) for l in open(R + "/medgemma/r12/own_holdout.jsonl")]; M = os.path.expanduser("~/modal-venv/bin/modal"); ref = {}
for r in rows:
    p = f"{D}/pages/{r['id']}.png"
    if not os.path.exists(p):
        t = f"{D}/_{r['id']}.jpg"; subprocess.run([M, "volume", "get", "--force", "mrd-medgemma-data", f"/r12/imgs/{r['id']}.jpg", t], check=True, capture_output=True)
        Image.open(t).convert("RGB").save(p); os.remove(t)
    ref[r["id"]] = r["transcription"]
json.dump(ref, open(D + "/reference.json", "w"), ensure_ascii=False); json.dump([r["id"] for r in rows if not r.get("r7_seen")], open(D + "/r7_unseen.json", "w"))
print("kn-own-holdout", len(ref), "pages; r7-unseen", sum(not r.get("r7_seen") for r in rows))
