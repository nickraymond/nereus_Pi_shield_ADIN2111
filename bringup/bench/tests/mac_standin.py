"""Lets the bench tests run on a Mac: stand-ins for the two Linux-only calls in spotter_bus.py and for the `timeout`
command that run_board.py runs on the shield's Pi. Does nothing on Linux.

Test setup only; spotter_bus.py itself still needs Linux. Import it after spotter_bus, in every process a test starts.
"""
import sys
import time

import spotter_bus as sb

if sys.platform == "darwin":
    # Like CLOCK_BOOTTIME, macOS's CLOCK_MONOTONIC has one zero for all processes and never steps with the wall clock
    sb.boottime = lambda: time.clock_gettime(time.CLOCK_MONOTONIC)
    sb.boot_id = lambda: "mac-test-boot"

# `timeout -k <kill after> <seconds> <command>` as run_board.py calls it: 124 when time is up, 137 if it had to be killed, signals
# passed on
TIMEOUT = """#!%s
import signal, subprocess, sys
assert sys.argv[1] == "-k", sys.argv
p = subprocess.Popen(sys.argv[4:])
for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(s, lambda n, _: p.send_signal(n))
try:
    rc = p.wait(float(sys.argv[3]))
    sys.exit(rc if rc >= 0 else 128 - rc)
except subprocess.TimeoutExpired:
    p.terminate()
try:
    p.wait(float(sys.argv[2]))
except subprocess.TimeoutExpired:
    p.kill()
    sys.exit(137)
sys.exit(124)
""" % sys.executable
TOOLS = (("timeout", TIMEOUT),) if sys.platform == "darwin" else ()
