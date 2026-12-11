#!/bin/bash
# Waits for both Gemini readers, then: tierize -> 7 cheap models on new tier2 -> escalate -> sonnet+opus -> assemble -> final labels -> GCS.
set -u
cd ~/rcr; source ~/rcr/env.sh; export PYTHONPATH=$HOME/repos/even-doc-classifier/classifier
PY=~/mrdcls-venv/bin/python; PR=~/repos/even-doc-classifier/classifier/panel/panel_run.py
while pgrep -f "v3_readers" >/dev/null; do sleep 30; done
echo "$(date +%T) readers done"; $PY tierize.py
$PY - <<'P'
import json,os
H=os.path.expanduser("~/rcr")
done=set(l.strip() for l in open(f"{H}/untitled_ids_batch1.txt"))
t2=[l.strip() for l in open(f"{H}/tier2_ids.txt") if l.strip()]
open(f"{H}/tier2_all.txt","w").write("\n".join(t2)+"\n")
print("tier2",len(t2),"new to panel",len([i for i in t2 if i not in done]))
P
for m in kimi qwen3vl gemma3 mistral3 novapro glite gflash; do $PY $PR $m ~/rcr/routed/pages ~/rcr/cls_$m.jsonl --workers 8 --ids ~/rcr/tier2_all.txt > ~/rcr/cls_$m.log 2>&1 & done; wait
echo "$(date +%T) cheap done"; $PY assemble.py A
for m in sonnet opus; do $PY $PR $m ~/rcr/routed/pages ~/rcr/cls_$m.jsonl --workers 8 --ids ~/rcr/escalate_ids.txt > ~/rcr/cls_$m.log 2>&1 & done; wait
echo "$(date +%T) escalation done"; $PY assemble.py B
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
