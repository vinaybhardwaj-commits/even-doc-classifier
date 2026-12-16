#!/bin/bash
# R12 Kannada driver. Stage 1 (this file, `train`): wait for the EHRC Opus reads (done file) or 17:00 IST, rebuild + render + assemble r12, deploy + spawn training (cap USD 50, never a local long-lived modal run).
#   bash medgemma/run_r12.sh train      -> prints the Function call id into ~/rcr/medgemma/r12/spawn.id
set -e; cd "$(dirname "$0")/.."; M=~/modal-venv/bin/modal; D=~/rcr/medgemma/r12; DONE=~/oc/ehrc-readpend/.bc/ehrc-readpend.done
if [ "$1" = "train" ]; then
  until [ -e "$DONE" ] || [ "$(TZ=Asia/Kolkata date +%H%M)" -ge 1700 ]; do sleep 60; done
  echo "start $(TZ=Asia/Kolkata date) done_file=$([ -e $DONE ] && echo yes || echo no)" >> $D/driver.log
  python3 medgemma/build_r12.py | tee $D/build.out; $M run medgemma/mrd_r12.py::render_own 2>&1 | grep -a "rendered" | tee -a $D/driver.log
  $M run medgemma/mrd_r12.py::assemble 2>&1 | grep -a "^{" | tee $D/assemble.out; cp $D/assemble.out $D/mix_report.txt
  $M deploy medgemma/train_lora.py 2>&1 | tail -2 >> $D/driver.log
  ~/modal-venv/bin/python3 medgemma/spawn_train.py --out ft/26b-r12 --setname r12 --init ft/26b-r7 --lr 3e-5 --gpu h100 | tee $D/spawn.id
  date +%s > $D/spawn.ts
fi
