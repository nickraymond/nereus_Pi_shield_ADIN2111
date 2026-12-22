#!/usr/bin/env python3
"""Switch a Spotter's Bristlemouth bus for unattended shield tests, and cut it if a test runs long.

Runs on the Pi that holds the Spotter's USB console, next to spotter_serial_monitor.py (bm_cam_legacy tools/), which
owns the port: a line written to <log_root>/<SPOT-ID>/cmd.txt is sent, and every console line lands in
<log_root>/<SPOT-ID>/console_YYYYMMDD.log. This script never opens the serial port.

    spotter_bus.py on --minutes 30      arm the deadline, then hold the bus on
    spotter_bus.py extend --minutes 15  new deadline, 15 min from now (total capped by max_total_min)
    spotter_bus.py off                  halt the shield's Pi, then cut the bus
    spotter_bus.py status
    spotter_bus.py guard                the service: cuts the bus at the deadline (shield-bus-guard.service)

The deadline lives on this Pi, so it holds if the test, the SSH link or the Mac goes away. It counts CLOCK_BOOTTIME, so
a clock step cannot move it; if this Pi reboots while a run is armed, the guard cuts the bus at once.

A cut is not instant: `bridge cfg commit` restarts the bridge, which holds the bus on for about 120 s before the
schedule turns it off (bm_cam_legacy Sprint23 RESULTS). Off means "on schedule": the bus still wakes for
off_duration_ms every off_interval_ms, and the guard halts the shield's Pi each time it finds it up.
"""
import argparse
import contextlib
import fcntl
import glob
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NEVER = {"SPOT-33361C"}  # field unit (nereus_hil_testing SPEC, constraint 3)
DEFAULTS = {
    "log_root": "/home/pi/spotter_logs",
    "state_dir": "/home/pi/shield_bus",
    "allow_send": False,        # true only once Nick has said this Spotter may be switched
    "dut": "",                  # ssh target of the shield's Pi, e.g. pi@shieldhost.local
    "max_total_min": 120,       # longest a run can be held on, extensions included
    "off_interval_ms": 5400000,  # 90 min: the longest interval used on these bridges so far
    "off_duration_ms": 120000,
    "consume_s": 10, "reply_s": 6, "on_s": 60, "cut_s": 240, "settle_s": 5,
    "guard_tick_s": 5, "guard_stale_s": 20, "retry_s": 60,
}


class BusError(Exception):
    pass


def load_config(path):
    with open(path) as f:
        cfg = dict(DEFAULTS, **json.load(f))
    if not re.fullmatch(r"SPOT-[0-9A-Za-z]+", cfg.get("spotter", "")):
        raise BusError("%s: 'spotter' must be a SPOT-ID" % path)
    if cfg["spotter"].upper() in NEVER:
        raise BusError("%s is a field unit: never switched from the bench" % cfg["spotter"])
    if not re.fullmatch(r"[0-9a-f]{16}", cfg.get("bridge", "")):
        raise BusError("%s: 'bridge' must be the 16-digit bridge node id" % path)
    if not cfg["dut"]:
        raise BusError("%s: 'dut' (ssh target of the shield's Pi) is missing" % path)
    return cfg


def boottime():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def boot_id():
    with open("/proc/sys/kernel/random/boot_id") as f:
        return f.read().strip()


class Console:
    """The monitor's cmd.txt and console log."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.dir = os.path.join(cfg["log_root"], cfg["spotter"])

    def _logs(self):
        return sorted(glob.glob(os.path.join(self.dir, "console_*.log")))

    def mark(self):
        logs = self._logs()
        if not logs:
            raise BusError("no console log in %s: is spotter_serial_monitor.py running?" % self.dir)
        return logs[-1], os.path.getsize(logs[-1])

    def since(self, mark):
        """Complete lines after the mark, across the monitor's midnight (UTC) file change."""
        name, pos = mark
        out = []
        for path in [p for p in self._logs() if p >= name]:
            with open(path, "rb") as f:
                f.seek(pos if path == name else 0)
                data = f.read()
            out += data[:data.rfind(b"\n") + 1].decode("utf-8", "replace").splitlines()
        return out

    def send(self, line):
        if not self.cfg["allow_send"]:
            raise BusError("allow_send is false in the config: nothing sent (%r)" % line)
        cmd = os.path.join(self.dir, "cmd.txt")
        if os.path.exists(cmd) and os.path.getsize(cmd):
            raise BusError("cmd.txt already holds an unsent line: is the monitor running?")
        mark = self.mark()
        with open(cmd, "w") as f:
            f.write(line + "\n")
        end = time.monotonic() + self.cfg["consume_s"]
        while os.path.getsize(cmd):
            if time.monotonic() > end:
                open(cmd, "w").close()  # do not leave a power command to be sent much later
                raise BusError("the monitor did not pick up %r in %g s" % (line, self.cfg["consume_s"]))
            time.sleep(0.05)
        return mark

    def wait(self, mark, test, timeout):
        end = time.monotonic() + timeout
        while True:
            got = test(self.since(mark))
            if got:
                return got
            if time.monotonic() > end:
                return None
            time.sleep(0.1)

    def set_key(self, key, value):
        """Set one bridge key and read it back: a failed set can be silent."""
        node = self.cfg["bridge"]
        self.send("bridge cfg set %s s u %s %d" % (node, key, value))
        time.sleep(min(1.0, self.cfg["reply_s"]))
        mark = self.send("bridge cfg get %s s %s" % (node, key))

        def reply(lines):
            vals = [m.group(1) for m in (re.search(r"Value: *(\d+)", x) for x in lines) if m]
            return vals[-1:] or None
        got = self.wait(mark, reply, self.cfg["reply_s"])
        if got != [str(value)]:
            raise BusError("%s reads back %s, wanted %d" % (key, got[0] if got else "nothing", value))

    def commit(self):
        return self.send("bridge cfg commit %s s" % self.cfg["bridge"])


def held_on(lines):
    """Bus on with no scheduled end (0xFFFFFFFF)."""
    return bus_state(lines) == "1" and any("power on for: 4294967295" in x for x in lines)


def is_off(lines):
    """Bus off by schedule. The commit's own restart can print a brief 0, so the 'power off for' line must be there."""
    return bus_state(lines) == "0" and any(re.search(r"power off for: [1-9]", x) for x in lines)


def bus_state(lines):
    vals = re.findall(r"Bridge bus power: ([01])", "\n".join(lines))
    return vals[-1] if vals else None


class Bus:
    def __init__(self, cfg, say=print):
        self.cfg, self.say = cfg, say
        self.con = Console(cfg)
        os.makedirs(cfg["state_dir"], exist_ok=True)
        self.path = os.path.join(cfg["state_dir"], "state.json")
        self.beat = os.path.join(cfg["state_dir"], "guard.json")

    # --- state -----------------------------------------------------------------------------
    @contextlib.contextmanager
    def lock(self):
        with open(os.path.join(self.cfg["state_dir"], "lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def _read(self, path):
        try:
            with open(path) as f:
                return json.load(f)
        except FileNotFoundError:
            return {}
        except ValueError:
            return {"mode": "armed", "boot": "unreadable state file"}  # fail towards a cut

    def _write(self, path, obj):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(obj, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def state(self):
        return self._read(self.path)

    def overdue(self, st):
        """Why an armed run must be cut now, or None."""
        if st.get("mode") != "armed":
            return None
        if st.get("boot") != boot_id():
            return "this Pi restarted during the run"
        if boottime() >= st["deadline"]:
            return "the run passed its time limit"
        return None

    def guard_alive(self):
        b = self._read(self.beat)
        return b.get("boot") == boot_id() and boottime() - b.get("t", -1e9) < self.cfg["guard_stale_s"]

    # --- the shield's Pi -------------------------------------------------------------------
    def dut(self, command):
        try:
            return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", self.cfg["dut"], command],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=15).returncode == 0
        except subprocess.TimeoutExpired:
            return False

    def halt_dut(self):
        """Clean shutdown, so the cut does not hit a mounted SD card. True if the Pi took the command."""
        return self.dut("sudo -n systemctl --no-block poweroff")

    # --- actions ---------------------------------------------------------------------------
    def on(self, minutes):
        self._minutes(minutes)
        if not self.cfg["allow_send"]:
            raise BusError("allow_send is false in the config")
        if not self.guard_alive():
            raise BusError("the guard is not running: start shield-bus-guard first, or nothing would cut a long run")
        with self.lock():
            if self.state().get("mode") in ("armed", "cutting"):
                raise BusError("a run is already armed or being cut: use extend or off")
            if self.dut("true"):
                raise BusError("%s is up: halt it first, a bridge commit cuts its power" % self.cfg["dut"])
            now = boottime()
            # Armed before anything is sent: if a later step fails, the guard still cuts the bus
            self._write(self.path, {"mode": "armed", "boot": boot_id(), "start": now, "deadline": now + minutes * 60})
            self.con.set_key("bridgePowerControllerEnabled", 0)
            mark = self.con.commit()
            if not self.con.wait(mark, held_on, self.cfg["on_s"]):
                raise BusError("the bus was not confirmed on; the guard will cut it at the deadline (or run off)")
        self.say("bus on, cut in %g min unless extended" % minutes)

    def extend(self, minutes):
        self._minutes(minutes)
        with self.lock():
            st = self.state()
            if st.get("mode") != "armed" or self.overdue(st):
                raise BusError("no live run to extend")
            deadline = boottime() + minutes * 60
            if deadline > st["start"] + self.cfg["max_total_min"] * 60:
                raise BusError("a run may last %g min in total" % self.cfg["max_total_min"])
            self._write(self.path, dict(st, deadline=deadline))
        self.say("cut in %g min" % minutes)

    def _minutes(self, minutes):
        if not 0 < minutes <= self.cfg["max_total_min"]:
            raise BusError("--minutes must be above 0 and at most %g" % self.cfg["max_total_min"])

    def cut(self, reason, only_if=None):
        with self.lock():
            if only_if and not only_if(self.state()):
                return
            self.say("cutting the bus: %s" % reason)
            self._write(self.path, {"mode": "cutting", "reason": reason})
            if self.halt_dut():
                time.sleep(self.cfg["settle_s"])
            else:
                self.say("the shield's Pi did not take a shutdown: cutting anyway")
            self.con.set_key("sampleIntervalMs", self.cfg["off_interval_ms"])
            self.con.set_key("sampleDurationMs", self.cfg["off_duration_ms"])
            self.con.set_key("bridgePowerControllerEnabled", 1)
            mark = self.con.commit()
            # The commit restarts the bus for ~120 s and boots the Pi again: halt it a second time
            end = time.monotonic() + self.cfg["cut_s"]
            halted = False
            while not is_off(self.con.since(mark)):
                if time.monotonic() > end:
                    raise BusError("BUS NOT CONFIRMED OFF after %g s" % self.cfg["cut_s"])
                halted = halted or self.halt_dut()
                time.sleep(min(1.0, self.cfg["guard_tick_s"]))
            self._write(self.path, {"mode": "off", "reason": reason})
        self.say("bus off")

    def guard(self, stop=lambda: False):
        """Service loop. Errors are printed (journal) and the cut is retried until it is confirmed."""
        retry_at = 0
        mark, awake = None, None  # console position read so far, last bus state seen after it
        while not stop():
            self._write(self.beat, {"boot": boot_id(), "t": boottime()})
            try:
                st = self.state()
                due = lambda s: self.overdue(s) or s.get("mode") == "cutting"
                if due(st) and time.monotonic() >= retry_at:
                    retry_at = time.monotonic() + self.cfg["retry_s"]
                    # Checked again under the lock: an extend or a finished off may have come first
                    self.cut(self.overdue(st) or st.get("reason", "unfinished cut"), only_if=due)
                elif st.get("mode") == "off":
                    # A scheduled wake: shut the Pi down before the window ends. Only when the console shows the
                    # bus come on: the shield may be on a bench supply, and that Pi is not ours to halt.
                    new = self.con.mark()
                    awake = bus_state(self.con.since(mark or new)) or awake
                    mark = new
                    if awake == "1":
                        self.halt_dut()
                else:
                    mark, awake = None, None
            except (BusError, OSError) as e:
                self.say("GUARD: %s" % e)
            time.sleep(self.cfg["guard_tick_s"])

    def status(self):
        st = self.state()
        self.say("guard: %s" % ("running" if self.guard_alive() else "NOT RUNNING"))
        line = "run: %s" % st.get("mode", "none")
        if st.get("mode") == "armed":
            line += ", " + (self.overdue(st) or "%.1f min left" % ((st["deadline"] - boottime()) / 60))
        self.say(line)
        logs = self.con._logs()
        seen = self.con.since((logs[-1], 0)) if logs else []
        self.say("bus (last console line today): %s" % {"1": "on", "0": "off"}.get(bus_state(seen), "unknown"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=os.path.join(HERE, "spotter_bus.json"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("on", "extend"):
        sub.add_parser(name).add_argument("--minutes", type=float, required=True)
    for name in ("off", "status", "guard"):
        sub.add_parser(name)
    a = ap.parse_args(argv)
    try:
        bus = Bus(load_config(a.config), say=lambda s: print(s, flush=True))
        if a.cmd in ("on", "extend"):
            getattr(bus, a.cmd)(a.minutes)
        elif a.cmd == "off":
            bus.cut("asked for")
        else:
            getattr(bus, a.cmd)()
    except (BusError, OSError) as e:
        print("spotter_bus: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
