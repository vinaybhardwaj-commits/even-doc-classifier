#!/bin/bash
cd ~/rcr; source env.sh
setsid nohup ~/mrdcls-venv/bin/python id_extract.py asia-south1 0 ~/rcr/id_out_0.jsonl > ~/rcr/id_0.log 2>&1 < /dev/null &
setsid nohup ~/mrdcls-venv/bin/python id_extract.py asia-southeast1 1 ~/rcr/id_out_1.jsonl > ~/rcr/id_1.log 2>&1 < /dev/null &
