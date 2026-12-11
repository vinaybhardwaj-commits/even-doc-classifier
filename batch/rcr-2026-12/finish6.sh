#!/bin/bash
# Late 31 RCR files: fetch -> route -> read titles -> tierize -> panel -> escalate -> assemble -> upload.
set -u; cd ~/rcr; source ~/rcr/env.sh; export PYTHONPATH=$HOME/repos/even-doc-classifier/classifier PANEL_MAXTOK=600; PY=~/mrdcls-venv/bin/python; RD=$PYTHONPATH; PR=$RD/panel/panel_run.py
$PY fetch_new.py
(cd ~/repos/even-doc-classifier && $PY -m classifier.ingest.format_router ~/rcr/route_manifest.jsonl ~/rcr/objects ~/rcr/routed --workers 6)
$PY - <<'P'
import json,os
H=os.path.expanduser("~/rcr"); P=f"{H}/routed/pages"; seen=set()
for fn in ("gemini_titles.jsonl","gemini_titles_B.jsonl"):
    for l in open(f"{H}/{fn}"):
        r=json.loads(l)
        if "error" not in r: seen.add(r["id"])
d=f"{H}/pages_D"; os.makedirs(d,exist_ok=True); n=0
for f in os.listdir(P):
    if f.endswith(".png") and f[:-4] not in seen and not os.path.exists(f"{d}/{f}"): os.symlink(f"{P}/{f}",f"{d}/{f}"); n+=1
print("pages to read",n)
P
$PY $RD/v3_readers.py gemini ~/rcr/pages_D ~/rcr/gemini_titles.jsonl --workers 32 --vocab forms
$PY tierize.py
cp tier2_ids.txt tier2_all.txt
for m in kimi qwen3vl gemma3 mistral3 novapro glite gflash; do $PY $PR $m ~/rcr/routed/pages ~/rcr/cls_$m.jsonl --workers 6 --ids ~/rcr/tier2_all.txt > ~/rcr/cls_$m.log 2>&1 & done; wait
$PY assemble.py A
for m in sonnet opus; do $PY $PR $m ~/rcr/routed/pages ~/rcr/cls_$m.jsonl --workers 8 --ids ~/rcr/escalate_ids.txt > ~/rcr/cls_$m.log 2>&1 & done; wait
$PY assemble.py B
$PY - <<'P'
import json,os,collections
H=os.path.expanduser("~/rcr"); out=open(f"{H}/final_labels.jsonl","w"); c=collections.Counter()
t2={json.loads(l)["id"]:json.loads(l) for l in open(f"{H}/final_untitled.jsonl")}
for l in open(f"{H}/tier1.jsonl"):
    r=json.loads(l); out.write(json.dumps({"id":r["id"],"form_code":r["form_code"],"decided_by":"title_rule"})+"\n"); c["title_rule"]+=1
for i,r in t2.items(): out.write(json.dumps(r)+"\n"); c[r["decided_by"]]+=1
out.close(); print("final",dict(c))
from google.cloud import storage
b=storage.Client(project="clinical-infra").bucket("clinical-infra-mrd-drive-mirror")
for f in ("final_labels.jsonl","tier1.jsonl","final_untitled.jsonl"): b.blob(f"work/rcr/{f}").upload_from_filename(f"{H}/{f}")
print("uploaded")
P
echo "$(date +%T) ALL DONE"
