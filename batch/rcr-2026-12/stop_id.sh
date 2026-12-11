#!/bin/bash
for p in $(pgrep -f "python id_extract"); do kill $p; done
