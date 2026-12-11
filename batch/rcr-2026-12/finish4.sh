#!/bin/bash
# Read the 1,297 pages the first readers missed, then rerun tierize -> panel -> escalation -> assemble -> upload (all resumable).
set -u
cd ~/rcr; source ~/rcr/env.sh; export PYTHONPATH=$HOME/repos/even-doc-classifier/classifier
PY=~/mrdcls-venv/bin/python; RD=~/repos/even-doc-classifier/classifier
$PY $RD/v3_readers.py gemini ~/rcr/pages_C ~/rcr/gemini_titles.jsonl --workers 48 --vocab forms > ~/rcr/gemini_C.log 2>&1
while pgrep -f "finish3[.]sh" >/dev/null; do sleep 20; done
sed -i 's/--workers 16/--workers 8/; s/--workers 12/--workers 8/' finish.sh
sed -n '/^echo "$(date +%T) readers done"/,$p' finish.sh > finish_tail.sh
bash -c "cd ~/rcr; source ~/rcr/env.sh; export PYTHONPATH=$PYTHONPATH; PY=$PY; PR=$RD/panel/panel_run.py; $(cat finish_tail.sh)"
