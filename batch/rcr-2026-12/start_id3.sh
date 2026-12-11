#!/bin/bash
cd ~/rcr; source env.sh; export ID_FILES=~/rcr/id3_files.jsonl
setsid nohup ~/mrdcls-venv/bin/python id_extract3.py asia-south1 0 ~/rcr/id3_out_0.jsonl > ~/rcr/id3_0.log 2>&1 < /dev/null &
setsid nohup ~/mrdcls-venv/bin/python id_extract3.py asia-southeast1 1 ~/rcr/id3_out_1.jsonl > ~/rcr/id3_1.log 2>&1 < /dev/null &
