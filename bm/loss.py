#!/usr/bin/env python3
"""Where do unanswered Bristlemouth messages get lost? Counts the same messages at every step on the Pi, both ways.

  sudo bm/loss.py --board 0037 [--secs 60]      (bus powered, neighbour on BM1, no other bm_sbc program running)

Echo messages of 1400 bytes go to the neighbour and come back (bm_sbc_echo_speed). Counted on the way out: by the app, at
the kernel's port (nft, frames over 1000 bytes), by the kernel driver, and by the PHY's frame checker as sent on the wire.
On the way back: by the PHY as received from the wire (with its error counts), the driver, the kernel, the app. The frame
checker counts one direction at a time, so every load runs twice. Loads: 12 messages in flight, then 1.
What is lost at none of our steps is lost on the wire outward, in the neighbour, or before our PHY counts a frame.
The driver and PHY also count small frames of others (heartbeats), so compare their two numbers with each other only.
"""

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import threading

import bench

FC_EN, FC_TX_SEL, RX_ERR = 0x8001, 0x8005, 0x8008  # MMD 0x1F; ADIN2111_phy_addr_rdef.h
FC_COUNTS = (("frames_h", 0x8009), ("frames_l", 0x800A), ("length_errors", 0x800B), ("align_errors", 0x800C),
             ("symbol_errors", 0x800D), ("oversize", 0x800E), ("undersize", 0x800F), ("odd_nibble", 0x8010),
             ("odd_preamble", 0x8011), ("false_carrier", 0x8013))
NFT = """table netdev bmloss {
 chain rx { type filter hook ingress device "%s" priority 0; meta length > 1000 counter; }
 chain tx { type filter hook egress device "%s" priority 0; meta length > 1000 counter; }
}"""


class Phy:
    """The PHY's frame checker. Reading RX_ERR latches the other counters."""
    def __init__(self, mii, ifn):
        self.lib, self.m, self.ifn = mii, mii.Mii(), ifn
        self.addr = self.m.phy_addr(ifn)

    def read(self, reg):
        return self.lib.mmd_read(self.m, self.ifn, self.addr, 0x1F, reg)

    def select(self, tx):
        self.lib.mmd_set(self.m, self.ifn, self.addr, 0x1F, FC_EN, 1)
        self.lib.mmd_set(self.m, self.ifn, self.addr, 0x1F, FC_TX_SEL, int(tx))

    def counts(self):
        out = {"rx_err": self.read(RX_ERR)}
        out.update((n, self.read(r)) for n, r in FC_COUNTS)
        out["frames"] = out.pop("frames_h") << 16 | out.pop("frames_l")
        return out


def nft_counts():
    t = subprocess.run(["nft", "list", "table", "netdev", "bmloss"], check=True, capture_output=True, text=True).stdout
    return {c: int(re.search(r"chain %s \{.*?counter packets (\d+)" % c, t, re.S)[1]) for c in ("rx", "tx")}


def driver_counts(ifn):
    out = bench.counters(ifn)
    for n in ("rx_packets", "tx_packets"):
        with open("/sys/class/net/%s/statistics/%s" % (ifn, n)) as f:
            out[n] = int(f.read())
    return out


def socket_drops(text):
    """Most drops of any packet socket in `ss -0 -n -m` (the d of skmem)."""
    return max([int(x) for x in re.findall(r"skmem:\([^)]*\bd(\d+)\)", text)] or [0])


def lost_at(text):
    return [float(x) for m in re.findall(r"ECHO lost_at_s=([\d.,]+)", text) for x in m.split(",")]


def delta(a, b):
    return {k: b[k] - a[k] for k in b}


def one(ifn, node, phy, tx, window, secs, work):
    if phy:
        phy.select(tx)
        idle = [phy.counts(), phy.counts()]  # the second shows whether a read clears the counters
    n0, d0 = nft_counts(), driver_counts(ifn)
    drops, stop = [0], threading.Event()

    def watch():
        while not stop.wait(0.5):
            drops[0] = max(drops[0], socket_drops(subprocess.run(["ss", "-0", "-n", "-m"], capture_output=True, text=True).stdout))
    w = threading.Thread(target=watch)
    w.start()
    try:
        text = bench.app("echo_speed", node, ifn, {"ECHO_SIZES": 1400, "ECHO_WINDOWS": window, "ECHO_STEP_S": secs,
                                                   "ECHO_FINAL_S": 0}, secs + 45, work)
    finally:
        stop.set()
        w.join()
    rows = bench.parse_echo(text)
    if not rows:
        sys.exit("no result from the echo app:\n" + text[-1500:])
    r = {"window": window, "phy_counts": "sent" if tx else "received", "app": rows[0], "kernel_big": delta(n0, nft_counts()),
         "driver": delta(d0, driver_counts(ifn)), "socket_drops": drops[0],
         "lost_at_s": lost_at(text)}
    if phy:
        r["phy_idle"], r["phy"] = idle, phy.counts()
    return r


def show(r):
    a, k, d = r["app"], r["kernel_big"], r["driver"]
    print("\n%d in flight, %.2f Mbit/s: %d sent, %d answered, %d unanswered (%.3f %%), %d answered late" % (
        r["window"], a["mbps"], a["sent"], a["ok"], a["sent"] - a["ok"], a["loss_pct"], a["late"]))
    print("  out:  app %d, kernel port %d, driver %d frames of any size" % (a["sent"], k["tx"], d["tx_packets"]))
    print("  back: driver %d frames of any size, kernel port %d, app %d in time + %d late, socket drops %d" % (
        d["rx_packets"], k["rx"], a["ok"], a["late"], r["socket_drops"]))
    if "phy" in r:
        print("  PHY, frames %s on the wire: %s   (two reads before the run: %d, %d)" % (
            r["phy_counts"], {n: v for n, v in r["phy"].items() if v or n == "frames"}, *[p["frames"] for p in r["phy_idle"]]))
    print("  driver errors: %s" % ({n: v for n, v in d.items() if v and "packets" not in n} or "none"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", required=True)
    ap.add_argument("--port", default="p0", choices=("p0", "p1"), help="p0 = BM1, p1 = BM2")
    ap.add_argument("--secs", type=int, default=60, help="length of each of the 4 runs")
    ap.add_argument("--ifn", help="tests only: this interface, without a PHY")
    a = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("run it with sudo")
    if subprocess.run(["pgrep", "-f", "/bm_sbc_"], capture_output=True).returncode == 0 and not a.ifn:
        sys.exit("a bm_sbc program is already running: stop it first")
    phy, ifn, node = None, a.ifn, "0x0b05"
    if not ifn:
        sys.path.insert(0, os.path.join(bench.HERE, "..", "bringup"))
        from shieldtest.hw import kdriver, linux, mii
        subprocess.run([os.path.join(bench.HERE, "adin_ifaces.sh")], check=True, stdout=subprocess.DEVNULL)
        node = subprocess.run([os.path.join(bench.HERE, "node_id.py")], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()
        ifn = kdriver.netdevs(linux.Shell())[a.port]
        phy = Phy(mii, ifn)
    subprocess.run(["nft", "delete", "table", "netdev", "bmloss"], capture_output=True)  # left by a killed run
    subprocess.run(["nft", "-f", "-"], input=NFT % (ifn, ifn), text=True, check=True)
    work, runs = "/tmp/bm_loss_%d" % os.getpid(), []
    os.makedirs(work)
    try:
        for window in (bench.WINDOW, 1):
            for tx in (False, True):
                runs.append(one(ifn, node, phy, tx, window, a.secs, work))
                show(runs[-1])
    finally:
        subprocess.run(["nft", "delete", "table", "netdev", "bmloss"])
        if phy:
            phy.select(False)  # the reset setting
        shutil.rmtree(work, ignore_errors=True)
    at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    d = bench.home(bench.OUT).replace("bm-bench", "bm-loss")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "%s_%s.json" % (at, a.board))
    with open(path, "w") as f:
        json.dump({"at": at, "board": a.board, "port": a.port, "runs": runs}, f, indent=1)
    if os.environ.get("SUDO_UID"):
        for p in (d, path):
            os.chown(p, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
    print("\nsaved %s" % path)


if __name__ == "__main__":
    main()
