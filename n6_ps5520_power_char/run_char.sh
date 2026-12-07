#!/bin/bash
# Pi side: start the INA3221 CH1 logger, run n6_ps5520_modes.py and time-stamp each N6 line on the Pi monotonic clock.
cd ~/n6_ps5520_power_char
M=~/nereus-camera-test-rig/.venv/bin/mpremote
PY=~/nereus-camera-test-rig/.venv/bin/python
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
nohup $PY log_ch1.py power_$STAMP.csv 2400 0.005 > logger.log 2>&1 &
sleep 10
timeout 2300 $M connect /dev/ttyACM0 run n6_ps5520_modes.py 2>&1 | $PY -u -c '
import sys, time
for line in sys.stdin:
    print("%.4f %s" % (time.monotonic(), line.rstrip()), flush=True)' > markers_$STAMP.txt
$PY -c 'import time; print("%.4f #P - deepsleep_end_expected" % time.monotonic())' >> markers_$STAMP.txt
wait
echo done > done.txt
