#!/usr/bin/env python3
"""Read-only INA3221 CH1 logger (N6 5 V) as fast as practical; reuses the rig's ina3221_log decode."""
import csv, sys, time
from datetime import datetime, timezone
sys.path.insert(0, "/home/pi/nereus-camera-test-rig/scripts")
import ina3221_log as ina
from smbus2 import SMBus
out, seconds, period = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 0.005
with SMBus(1) as bus, open(out, "w", newline="") as f:
    ids = ina.identify(bus, ina.ADDR)
    f.write(f"# INA3221 bus 1 0x40 CH1 manuf=0x{ids['manuf']:04x} config=0x{ids['config']:04x} read-only; period {period}s\n")
    w = csv.writer(f); w.writerow(["mono_s", "wall_utc", "bus_v", "shunt_mv", "ma", "mw", "error"])
    t0 = time.monotonic(); nxt = t0; n = 0
    while time.monotonic() - t0 < seconds:
        t = time.monotonic()
        wall = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        try:
            v, mv, ma = ina.read_channel(bus, ina.ADDR, 1)
            w.writerow([f"{t:.4f}", wall, f"{v:.3f}", f"{mv:.3f}", f"{ma:.2f}", f"{v*ma:.2f}", ""])
        except Exception as e:
            w.writerow([f"{t:.4f}", wall, "", "", "", "", repr(e)])
        n += 1
        if n % 200 == 0: f.flush()
        nxt += period
        time.sleep(max(0.0, nxt - time.monotonic()))
print(f"log_ch1: {n} rows in {seconds}s", file=sys.stderr)
