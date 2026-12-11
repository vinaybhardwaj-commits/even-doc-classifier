#!/bin/bash
cd ~/rcr; source env.sh; export ID_FILES=~/rcr/id2_files.jsonl
setsid nohup ~/mrdcls-venv/bin/python id_extract2.py asia-south1 0 ~/rcr/id2_out_0.jsonl > ~/rcr/id2_0.log 2>&1 < /dev/null &
setsid nohup ~/mrdcls-venv/bin/python id_extract2.py asia-southeast1 1 ~/rcr/id2_out_1.jsonl > ~/rcr/id2_1.log 2>&1 < /dev/null &
