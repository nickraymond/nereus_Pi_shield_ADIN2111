#!/usr/bin/env python3
"""One repeatable speed benchmark of a Bristlemouth link, to compare cables. About 4 minutes; run on the Pi as root:

  sudo bm/bench.py run --label short --cable-m 1 --board 0037        (bus powered, neighbour on BM1; nothing else running)
  bm/bench.py compare                                                (table of all runs, newest last)
  sudo bm/bench.py soak --minutes 100 --board 0037                   (full speed for long; one line per minute, kept as it goes)

Measures: link-up time (3 times), signal quality, supply voltage at the board, echo speed and loss (bm_sbc_echo_speed:
message sizes at 12 in flight, then 1400 bytes for a minute) and a file over the bus and back (bm_sbc_file_echo, 3 times).
Speeds are data in one direction; the same amount flows back at the same time. One JSON file per run.
Taking the link down for the link-up time: the neighbour is lost for a moment, power is not touched.
"""

import argparse
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = "~/NereusData/nereus_Pi_shield_ADIN2111/bm-bench"
APPS = "~/bm_sbc_build/bm_sbc/build/all"
FILE_BYTES = 12_000_000
SIZES = (64, 512, 1024, 1400)
WINDOW = 12
STEP_S, LONG_S, FILE_RUNS = 10, 60, 3


def home(path):
    """~ of the person who called sudo, not root's."""
    user = os.environ.get("SUDO_USER")
    return os.path.expanduser(path.replace("~", "~" + user, 1) if user else path)


def numbers(line):
    return {k: float(v) if "." in v else int(v) for k, v in re.findall(r"(\w+)=(-?\d+(?:\.\d+)?)(?=\s|$)", line)}


def parse_echo(text):
    """-> one dict per "ECHO step" line, with loss in percent."""
    rows = [numbers(l) for l in text.splitlines() if "ECHO step" in l]
    for r in rows:
        r["loss_pct"] = round(100.0 * (r["sent"] - r["ok"]) / r["sent"], 4) if r.get("sent") else None
    return rows


def parse_file(text):
    for l in text.splitlines():
        if "FE done" in l:
            return dict(numbers(l), identical="identical=yes" in l)
    return {"failed": next((l for l in text.splitlines() if "FE FAILED" in l), "no FE done line")}


def app(name, node, adin, env, seconds, work, each=None):
    """each(text so far): called about 5 times a second."""
    exe = os.path.join(home(APPS), "bm_sbc_" + name)
    cmd = [exe, "--log-dir", work, "--node-id", node, "--socket-dir", work, "--cfg-dir", work, "--adin", adin]
    log = os.path.join(work, name + ".out")
    with open(log, "w") as out:
        p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT,
                             env=dict(os.environ, BM_SBC_LOG_STDOUT="1", **{k: str(v) for k, v in env.items()}))
    end = time.monotonic() + seconds
    try:
        while True:
            with open(log, errors="replace") as f:
                text = f.read()
            if re.search(r"(ECHO done|FE done .*|FE FAILED.*)\n", text) or p.poll() is not None or time.monotonic() > end:
                return text
            if each:
                each(text)
            time.sleep(0.2)
    finally:
        p.kill()
        p.wait()


def link_up_s(ifn, timeout=20):
    subprocess.run(["ip", "link", "set", ifn, "down"], check=True)
    time.sleep(1)
    t0 = time.monotonic()
    subprocess.run(["ip", "link", "set", ifn, "up"], check=True)
    while time.monotonic() - t0 < timeout:
        try:
            with open("/sys/class/net/%s/carrier" % ifn) as f:
                if f.read().strip() == "1":
                    return round(time.monotonic() - t0, 2)
        except OSError:
            pass
        time.sleep(0.02)
    return None


def counters(ifn):
    d = "/sys/class/net/%s/statistics/" % ifn
    out = {}
    for n in ("rx_errors", "tx_errors", "rx_dropped", "tx_dropped", "rx_crc_errors"):
        with open(d + n) as f:
            out[n] = int(f.read())
    return out


def mse_raw(mii, m, ifn):
    """Plain reads: the kernel's 1 Hz poll can spoil two in a row under traffic; the median of five drops them."""
    return median([mii.mmd_read(m, ifn, m.phy_addr(ifn), 0x01, 0x830B) for _ in range(5)])


def prepare(port):
    """-> (interface, node ID, a function that reads the link's quality)"""
    if os.geteuid() != 0:
        sys.exit("run it with sudo")
    if subprocess.run(["pgrep", "-f", "/bm_sbc_"], capture_output=True).returncode == 0:
        sys.exit("a bm_sbc program is already running: stop it first")
    sys.path.insert(0, os.path.join(HERE, "..", "bringup"))
    from shieldtest.hw import kdriver, linux, mii, pins
    from shieldtest.hw.ina232 import Ina232
    from shieldtest.stages.net import parse_sqi
    subprocess.run([os.path.join(HERE, "adin_ifaces.sh")], check=True, stdout=subprocess.DEVNULL)
    node = subprocess.run([os.path.join(HERE, "node_id.py")], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()
    ifn = kdriver.netdevs(linux.Shell())[port]
    m, ina = mii.Mii(), Ina232(linux.I2C(pins.I2C0_BUS))
    ina.setup()
    time.sleep(0.2)

    def quality():
        eth = subprocess.run(["ethtool", ifn], capture_output=True, text=True).stdout
        return {"sqi": parse_sqi(eth), "mse_raw": mse_raw(mii, m, ifn), "vbus_v": round(ina.bus_v(), 2)}
    return ifn, node, quality


def commit():
    return subprocess.run(["git", "-c", "safe.directory=*", "-C", HERE, "rev-parse", "--short", "HEAD"],
                          capture_output=True, text=True).stdout.strip()


def give_back(*paths):
    """Files made under sudo belong to the person who called it."""
    if os.environ.get("SUDO_UID"):
        for p in paths:
            os.chown(p, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))


def pi_state(ifn):
    with open("/sys/class/thermal/thermal_zone0/temp") as f:
        temp = int(f.read()) / 1000
    with open("/sys/class/net/%s/carrier_down_count" % ifn) as f:
        downs = int(f.read())
    t = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True).stdout.strip()
    return {"temp_c": round(temp, 1), "link_downs": downs, "throttled": t.partition("=")[2]}


def soak(a):
    ifn, node, quality = prepare(a.port)
    at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    d = home(OUT).replace("bm-bench", "bm-soak")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "%s_%s.jsonl" % (at, a.board))
    before, state0, rows, started = counters(ifn), pi_state(ifn), [], time.monotonic()
    work = "/tmp/bm_soak_%d" % os.getpid()
    os.makedirs(work)
    out = open(path, "w", buffering=1)
    give_back(d, path)

    def each(text):
        """Write a line for every finished minute, so a cut run keeps what it measured."""
        for e in parse_echo(text)[len(rows):]:
            s = pi_state(ifn)
            row = {"minute": len(rows) + 1, "t_s": round(time.monotonic() - started), "mbps": e["mbps"], "sent": e["sent"],
                   "ok": e["ok"], "corrupt": e["corrupt"], "rtt_avg_ms": e["rtt_avg_ms"], "rtt_max_ms": e["rtt_max_ms"],
                   "temp_c": s["temp_c"], "throttled": s["throttled"], "link_downs": s["link_downs"] - state0["link_downs"],
                   "port_errors": sum(v - before[k] for k, v in counters(ifn).items())}
            row.update(quality())
            rows.append(row)
            out.write(json.dumps(row) + "\n")
            os.fsync(out.fileno())
            print("min %(minute)d: %(mbps).2f Mbit/s, %(sent)d sent, %(ok)d answered, %(temp_c)s C, SQI %(sqi)s, %(vbus_v)s V, "
                  "link downs %(link_downs)d, port errors %(port_errors)d" % row, flush=True)
    try:
        text = app("echo_speed", node, ifn, {"ECHO_SIZES": ",".join(["1400"] * a.minutes), "ECHO_WINDOWS": WINDOW,
                                             "ECHO_STEP_S": 60, "ECHO_FINAL_S": 0}, a.minutes * 60 + 60, work, each)
        each(text)
    finally:
        out.close()
        shutil.rmtree(work, ignore_errors=True)
    print(soak_summary(rows, a.minutes))
    print("saved %s" % path)
    bad = soak_faults(rows, a.minutes) + (["neighbour lost"] if "NEIGHBOR_DOWN" in text else [])
    print("SOAK result: %s" % (", ".join(bad) if bad else "good"))
    sys.exit(1 if bad else 0)


def soak_faults(rows, wanted):
    """What makes a soak not good. Unanswered messages alone don't, up to 1 % in a minute: the summary gives the number."""
    return [name for name, bad in (
        ("not every minute measured", len(rows) < wanted),
        ("link went down", any(r["link_downs"] for r in rows)),
        ("corrupt messages", any(r["corrupt"] for r in rows)),
        ("port errors", any(r["port_errors"] for r in rows)),
        ("a minute with over 1 % unanswered", any(r["ok"] < 0.99 * r["sent"] or not r["sent"] for r in rows))) if bad]


def soak_summary(rows, wanted):
    if not rows:
        return "SOAK: nothing measured"
    sent, ok = sum(r["sent"] for r in rows), sum(r["ok"] for r in rows)
    sqi = [r["sqi"] for r in rows if r["sqi"] is not None] or ["?"]
    return ("SOAK %d of %d min: %.2f Mbit/s median (%.2f-%.2f), %d of %d unanswered (%.3f %%), %d corrupt, link downs %d, port errors %d, "
            "SQI %s-%s, %.1f-%.1f C, %.2f-%.2f V" % (
                len(rows), wanted, median([r["mbps"] for r in rows]), min(r["mbps"] for r in rows), max(r["mbps"] for r in rows),
                sent - ok, sent, 100 * (sent - ok) / sent if sent else 100, sum(r["corrupt"] for r in rows), rows[-1]["link_downs"],
                rows[-1]["port_errors"], min(sqi), max(sqi),
                min(r["temp_c"] for r in rows), max(r["temp_c"] for r in rows),
                min(r["vbus_v"] for r in rows), max(r["vbus_v"] for r in rows)))


def run(a):
    ifn, node, quality = prepare(a.port)
    adin = ifn  # only this port goes to the apps, so nothing else is measured
    r = {"at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "label": a.label,
         "cable_m": a.cable_m, "board": a.board, "port": a.port,
         "commit": commit()}
    r["link_up_s"] = [link_up_s(ifn) for _ in range(3)]
    print("link up in %s s" % r["link_up_s"])
    if r["link_up_s"][-1] is None:
        sys.exit("no link on %s (%s): check the cable and the other end" % (ifn, a.port))
    subprocess.run([os.path.join(HERE, "adin_ifaces.sh")], check=True, stdout=subprocess.DEVNULL)

    work = "/tmp/bm_bench_%d" % os.getpid()
    os.makedirs(work)
    before = counters(ifn)
    try:
        r["before"] = quality()
        t = app("echo_speed", node, adin, {"ECHO_SIZES": ",".join(map(str, SIZES)), "ECHO_WINDOWS": WINDOW,
                                           "ECHO_STEP_S": STEP_S, "ECHO_FINAL_S": 0.1}, len(SIZES) * STEP_S + 45, work)
        r["echo"] = parse_echo(t)
        t = app("echo_speed", node, adin, {"ECHO_SIZES": 1400, "ECHO_WINDOWS": WINDOW, "ECHO_STEP_S": LONG_S,
                                           "ECHO_FINAL_S": 0.1}, LONG_S + 45, work)
        r["echo_long"] = (parse_echo(t) or [None])[0]
        src = os.path.join(work, "in.bin")
        with open(src, "wb") as f:
            f.write(os.urandom(FILE_BYTES))
        r["file"] = [parse_file(app("file_echo", node, adin, {"FE_FILE": src, "FE_OUT": src + ".out",
                                                              "FE_WINDOW": WINDOW}, 120, work)) for _ in range(FILE_RUNS)]
        r["after"] = quality()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    r["port_errors"] = {k: v - before[k] for k, v in counters(ifn).items()}

    d = home(OUT)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "%s_%s.json" % (r["at"].replace(":", "").replace("+0000", "Z"), re.sub(r"\W+", "-", a.label)))
    with open(path, "w") as f:
        json.dump(r, f, indent=1)
    give_back(d, path)
    print(table([r]))
    print("saved %s" % path)


def median(v):
    v = sorted(x for x in v if x is not None)
    return v[len(v) // 2] if v else None


def table(runs):
    """Markdown: one column per run."""
    def echo(r, size, key):
        return next((e.get(key) for e in r.get("echo", []) if e.get("size") == size), None)

    def files(r, key):
        return median([f.get(key) for f in r.get("file", [])])

    rows = [("Cable (m)", lambda r: r.get("cable_m")),
            ("Link up (s, median)", lambda r: median(r.get("link_up_s", []))),
            ("Signal quality (0-7), before / after", lambda r: "%s / %s" % (r["before"]["sqi"], r["after"]["sqi"])),
            ("PHY mean square error (raw, lower is better)", lambda r: "%s / %s" % (r["before"]["mse_raw"], r["after"]["mse_raw"])),
            ("Voltage at the board (V)", lambda r: r["before"]["vbus_v"])]
    rows += [("Echo %d bytes (Mbit/s)" % s, lambda r, s=s: echo(r, s, "mbps")) for s in SIZES]
    rows += [("1400 bytes, 1 min (Mbit/s)", lambda r: (r.get("echo_long") or {}).get("mbps")),
             ("1400 bytes, 1 min, lost (%)", lambda r: (r.get("echo_long") or {}).get("loss_pct")),
             ("1400 bytes, 1 min, round trip (ms)", lambda r: (r.get("echo_long") or {}).get("rtt_avg_ms")),
             ("12 MB file and back (s, median)", lambda r: files(r, "secs")),
             ("12 MB file and back (Mbit/s, median)", lambda r: files(r, "mbps")),
             ("Files identical", lambda r: "%d of %d" % (sum(bool(f.get("identical")) for f in r["file"]), len(r["file"]))),
             ("Pieces resent, all files", lambda r: sum(f.get("resends", 0) for f in r["file"])),
             ("Port errors", lambda r: sum(r.get("port_errors", {}).values()))]
    out = ["| | " + " | ".join("%s (%s)" % (r["label"], r["at"][5:16].replace("T", " ")) for r in runs) + " |",
           "|---" * (len(runs) + 1) + "|"]
    for name, get in rows:
        cells = []
        for r in runs:
            try:
                v = get(r)
            except (KeyError, TypeError):
                v = None
            cells.append("-" if v is None else str(v))
        out.append("| %s | %s |" % (name, " | ".join(cells)))
    return "\n".join(out)


def compare(a):
    paths = a.files or sorted(glob.glob(os.path.join(home(OUT), "*.json")))
    if not paths:
        sys.exit("no runs in %s" % home(OUT))
    runs = []
    for p in paths:
        with open(p) as f:
            runs.append(json.load(f))
    print(table(runs))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("run")
    s.add_argument("--label", required=True, help="name of this setup, such as 20m")
    s.add_argument("--cable-m", type=float, help="cable length in metres; leave out if not known")
    s.add_argument("--board", required=True)
    s.add_argument("--port", default="p0", choices=("p0", "p1"), help="p0 = BM1, p1 = BM2")
    s.set_defaults(fn=run)
    s = sub.add_parser("soak")
    s.add_argument("--minutes", type=int, required=True)
    s.add_argument("--board", required=True)
    s.add_argument("--port", default="p0", choices=("p0", "p1"), help="p0 = BM1, p1 = BM2")
    s.set_defaults(fn=soak)
    s = sub.add_parser("compare")
    s.add_argument("files", nargs="*")
    s.set_defaults(fn=compare)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
