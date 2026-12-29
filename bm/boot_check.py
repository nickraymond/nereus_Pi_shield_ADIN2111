#!/usr/bin/env python3
"""One line per power-up: did the board come up, link and find its Bristlemouth neighbour, and how fast?

  sudo bm/boot_check.py install      check at every boot from now on, before SSH starts (so the bench guard, which shuts
                                     the Pi down once SSH answers, waits for it; 50 s at most)
  sudo bm/boot_check.py remove
  bm/boot_check.py show

Times are seconds since the kernel started, so add the few seconds of the Pi's firmware for the time from power on.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time

import bench

UNIT = "/etc/systemd/system/shield-boot-check.service"
TEXT = """[Unit]
Description=Shield power-up check (bm/boot_check.py)
After=local-fs.target systemd-modules-load.service systemd-udev-trigger.service
Before=ssh.service
[Service]
Type=oneshot
Environment=SUDO_USER=%s
ExecStart=%s run
TimeoutStartSec=50
[Install]
WantedBy=multi-user.target
"""


def uptime():
    with open("/proc/uptime") as f:
        return float(f.read().split()[0])


def wait_for(what, until):
    while uptime() < until:
        v = what()
        if v:
            return v
        time.sleep(0.1)
    return None


def carrier(ifn):
    try:
        with open("/sys/class/net/%s/carrier" % ifn) as f:
            return f.read().strip() == "1"
    except OSError:
        return False


def check(r):
    sys.path.insert(0, os.path.join(bench.HERE, "..", "bringup"))
    from shieldtest.hw import kdriver, linux
    end = r["start_s"] + 42
    ports = wait_for(lambda: (lambda n: n if n.get("p0") and n.get("p1") else None)(kdriver.netdevs(linux.Shell())), end)
    r["ports_s"] = uptime() if ports else None
    if not ports:
        return
    ifn = ports["p0"]
    subprocess.run(["ip", "link", "set", ifn, "up"], check=True)
    r["link_s"] = uptime() if wait_for(lambda: carrier(ifn), end) else None
    subprocess.run([os.path.join(bench.HERE, "adin_ifaces.sh")], check=True, stdout=subprocess.DEVNULL)
    node = subprocess.run([os.path.join(bench.HERE, "node_id.py")], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()
    work = "/tmp/bm_boot_check"
    os.makedirs(work, exist_ok=True)
    r["app_s"] = uptime()
    text = bench.app("echo_speed", node, ifn, {"ECHO_SIZES": 1400, "ECHO_WINDOWS": bench.WINDOW, "ECHO_STEP_S": 3,
                                               "ECHO_FINAL_S": 0}, max(1, end - uptime()), work)
    shutil.rmtree(work, ignore_errors=True)
    m = re.search(r"NEIGHBOR_UP node=(\w+)", text)
    r["neighbour"] = m[1] if m else None
    r["done_s"] = uptime()
    r["echo"] = (bench.parse_echo(text) or [None])[0]


def path():
    return os.path.join(bench.home(bench.OUT).replace("bm-bench", "bm-boot"), "boots.jsonl")


def run():
    with open("/proc/sys/kernel/random/boot_id") as f:
        r = {"boot_id": f.read().strip(), "start_s": uptime()}
    try:
        check(r)
    except Exception as e:  # a failed check is a result too
        r["error"] = "%s: %s" % (type(e).__name__, e)
    r["ok"] = bool(r.get("echo") and r["echo"]["ok"] and "error" not in r)
    r["clock"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")  # not yet set by NTP at this point
    os.makedirs(os.path.dirname(path()), exist_ok=True)
    with open(path(), "a") as f:
        f.write(json.dumps(r) + "\n")
        f.flush()
        os.fsync(f.fileno())


def main():
    what = sys.argv[1] if len(sys.argv) == 2 else ""
    if what in ("install", "remove", "run") and os.geteuid() != 0:
        sys.exit("run it with sudo")
    if what == "run":
        run()
    elif what == "install":
        with open(UNIT, "w") as f:
            f.write(TEXT % (os.environ.get("SUDO_USER", "root"), os.path.abspath(__file__)))
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "enable", os.path.basename(UNIT)], check=True)
    elif what == "remove":
        subprocess.run(["systemctl", "disable", os.path.basename(UNIT)], check=True)
        os.remove(UNIT)
        subprocess.run(["systemctl", "daemon-reload"], check=True)
    elif what == "show":
        with open(path()) as f:
            rows = [json.loads(l) for l in f if l.strip()]
        print("ok     ports_s  link_s  done_s  Mbit/s  unanswered  neighbour")
        for r in rows:
            e = r.get("echo") or {}
            print("%-6s %-8s %-7s %-7s %-7s %-11s %s %s" % (r["ok"], r.get("ports_s"), r.get("link_s"), r.get("done_s"), e.get("mbps"),
                                                           e.get("sent", 0) - e.get("ok", 0), r.get("neighbour"), r.get("error", "")))
        print("%d of %d power-ups good" % (sum(r["ok"] for r in rows), len(rows)))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
