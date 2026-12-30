#!/usr/bin/env python3
"""Switch a Spotter's Bristlemouth bus for unattended shield tests, and cut it if a test runs long.

Runs on the Pi that holds the Spotter's USB console, next to spotter_serial_monitor.py (bm_cam_legacy tools/), which
owns the port: a line written to <log_root>/<SPOT-ID>/cmd.txt is sent, and every console line lands in
<log_root>/<SPOT-ID>/console_YYYYMMDD.log. This script never opens the serial port.

    spotter_bus.py on --minutes 30      arm the deadline, then hold the bus on
    spotter_bus.py extend --minutes 15  new deadline, 15 min from now (total capped by max_total_min)
    spotter_bus.py off                  halt the shield's Pi, then cut the bus
    spotter_bus.py release              the guard leaves the shield's Pi alone (before bench-supply work)
    spotter_bus.py restore              put back the bridge schedule found before the first change
    spotter_bus.py status
    spotter_bus.py guard                the service: cuts the bus at the deadline (shield-bus-guard.service)

The deadline lives on this Pi, so it holds if the test, the SSH link or the Mac goes away. It counts CLOCK_BOOTTIME, so
a clock step cannot move it; if this Pi reboots while a run is armed, the guard cuts the bus at once. The guard treats
anything it cannot read as a valid state as a reason to cut.

A cut is not instant: `bridge cfg commit` restarts the bridge, which holds the bus on for about 120 s before the
schedule turns it off (bm_cam_legacy Sprint23 RESULTS). Off means "on schedule": the bus still wakes for
off_duration_ms every off_interval_ms, and the guard halts the shield's Pi if it booted in that wake.
"""
import argparse
import contextlib
import fcntl
import glob
import ipaddress
import json
import math
import os
import re
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# The only Spotters this script may switch. Nick, 2026-12-22, on SPOT-33507C: "You now control that spotter".
ALLOWED = {"SPOT-33507C"}
CONTROL, INTERVAL, DURATION = "bridgePowerControllerEnabled", "sampleIntervalMs", "sampleDurationMs"
DEFAULTS = {
    "log_root": "/home/pi/spotter_logs",
    "state_dir": "/home/pi/shield_bus",
    "allow_send": False,        # true only once Nick has said this Spotter may be switched
    "max_total_min": 120,       # longest a run can be held on, extensions included
    "off_interval_ms": 5400000,  # 90 min: the longest interval used on these bridges so far
    "off_duration_ms": 120000,
    "min_free_mb": 200,         # the monitor stops when it cannot write its log, and then nothing can be sent
    "consume_s": 10, "set_s": 1, "reply_s": 6, "on_s": 60, "cut_s": 240, "settle_s": 15, "ssh_s": 15,
    "guard_tick_s": 5, "guard_stale_s": 20, "retry_s": 60,
    # From the halt command to the commit, which drops the bus for a moment: at least settle_s (2026-12-29: an idle
    # nereus004 was off after 5-9 s), then until the bus current shows the Pi off (0037: 15 mA off, 33 or more on), at
    # most settle_max_s
    "settle_max_s": 60, "pi_off_ma": 22,
    "blind_s": 1800,            # silent console: how long before an unconfirmed cut is sent again
}
POLL_S = 0.05  # how often files are looked at while waiting
READING = re.compile(r"power \| tick: .*?voltage: (-?[\d.]+), current: (-?[\d.]+)")  # every 10 s, the bus side
TARGET = ("spotter", "bridge", "dut", "log_root")


class BusError(Exception):
    pass


UNREADABLE = object()


def load_config(path):
    with open(path) as f:
        given = json.load(f)
    if not isinstance(given, dict):
        raise BusError("%s: must be a JSON object" % path)
    cfg = dict(DEFAULTS, **given)
    for key, default in DEFAULTS.items():
        v = cfg[key]
        if isinstance(default, bool):
            ok = isinstance(v, bool)
        elif isinstance(default, str):
            ok = isinstance(v, str) and v
        else:
            ok = is_number(v) and v > 0
        if not ok:
            raise BusError("%s: bad value for %r: %r" % (path, key, v))
    if cfg.get("spotter") not in ALLOWED:
        raise BusError("%s: %r is not in ALLOWED in spotter_bus.py" % (path, cfg.get("spotter")))
    if not re.fullmatch(r"[0-9a-f]{16}", str(cfg.get("bridge"))):
        raise BusError("%s: 'bridge' must be the 16-digit bridge node id" % path)
    try:
        user, host = str(cfg.get("dut")).split("@")
        ipaddress.IPv4Address(host)
    except ValueError:
        raise BusError("%s: 'dut' must be user@IPv4 (reserve the address): a .local name that does not resolve "
                       "cannot be told from a Pi that is off" % path)
    return cfg


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def boottime():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def boot_id():
    with open("/proc/sys/kernel/random/boot_id") as f:
        return f.read().strip()


class Console:
    """The monitor's cmd.txt and console log."""

    def __init__(self, cfg, authorized):
        self.cfg, self.authorized = cfg, authorized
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
        if not self.authorized:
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
            time.sleep(POLL_S)
        return mark

    def send_proven(self, line):
        """send(), then see the monitor report it. It empties cmd.txt before it writes to the port, so a line can still be
        lost there; it logs SENT only once the port took it."""
        events = os.path.join(self.cfg["log_root"], "events.log")
        want = "[%s] >>> SENT: %s" % (self.cfg["spotter"], line)
        pos = os.path.getsize(events)
        mark = self.send(line)
        end = time.monotonic() + self.cfg["reply_s"]
        while True:
            with open(events, "rb") as f:
                f.seek(pos)
                if any(x.endswith(want) for x in f.read().decode("utf-8", "replace").splitlines()):
                    return mark
            if time.monotonic() > end:
                raise BusError("the monitor did not report %r as sent" % line)
            time.sleep(POLL_S)

    def wait(self, mark, test, timeout):
        end = time.monotonic() + timeout
        while True:
            got = test(self.since(mark))
            if got:
                return got
            if time.monotonic() > end:
                return None
            time.sleep(POLL_S)

    def set_key(self, key, value):
        """Set one bridge key and read it back: a failed set can be silent."""
        node = self.cfg["bridge"]
        self.send("bridge cfg set %s s u %s %d" % (node, key, value))
        time.sleep(self.cfg["set_s"])
        got = self.get_key(key)
        if got != value:
            raise BusError("%s reads back %s, wanted %d" % (key, got, value))

    def get_key(self, key):
        mark = self.send("bridge cfg get %s s %s" % (self.cfg["bridge"], key))

        def reply(lines):
            vals = [m.group(1) for m in (re.search(r"Value: *(\d+)", x) for x in lines) if m]
            return vals[-1:] or None
        got = self.wait(mark, reply, self.cfg["reply_s"])
        return int(got[0]) if got else None

    def commit(self):
        return self.send("bridge cfg commit %s s" % self.cfg["bridge"])


def printed(lines):
    """Anything from the Spotter itself, not counting an echo of what was sent."""
    return [x for x in lines if x.strip() and "bridge cfg " not in x]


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
        d = cfg["state_dir"]
        os.makedirs(d, exist_ok=True)
        if os.geteuid() != os.stat(d).st_uid:
            raise BusError("run this as the owner of %s, not with sudo: the guard must be able to use its files" % d)
        self.path = os.path.join(d, "state.json")
        self.beat = os.path.join(d, "guard.json")
        self.live = None   # target of the last armed or unfinished run seen, in case the state file is lost
        self.done = None   # raw state file whose run was cut although the new state could not be saved
        self.blind = None  # a cut sent to a silent console, in case the state cannot be saved
        self.armed = None  # the state this object's `on` armed: names that run for off(only=...)
        self.lock_s = None  # tests set it; otherwise lock_time()

    def lock_time(self):
        """Above the longest healthy action: every console step at its full timeout, both waits, three ssh calls."""
        c = self.cfg
        return self.lock_s or 1.5 * (c["cut_s"] + c["on_s"] + max(c["settle_s"], c["settle_max_s"]) + 3 * c["ssh_s"]
                                     + 14 * (c["consume_s"] + c["reply_s"]) + 4 * c["set_s"])

    # --- state -----------------------------------------------------------------------------
    @contextlib.contextmanager
    def lock(self, force=False):
        """One actor at a time. force: go on after lock_time(), which is longer than any healthy action takes."""
        with open(os.path.join(self.cfg["state_dir"], "lock"), "w") as f:
            end = time.monotonic() + self.lock_time()
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > end:
                        if not force:
                            raise BusError("another spotter_bus command is still busy")
                        self.say("GUARD: a stuck command holds the lock, going on without it")
                        break
                    time.sleep(POLL_S)
            yield

    def _save(self, path, obj):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(obj, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def _raw(self):
        try:
            with open(self.path, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def state(self):
        """The saved state; {"mode": "bad"} for anything that is not exactly one of the known states."""
        try:
            try:
                raw = self._raw()
            except OSError:
                return {"mode": "off" if self.done is UNREADABLE else "bad"}
            if raw is None:
                return {"mode": "none"}
            if raw == self.done:
                return {"mode": "off"}
            st = json.loads(raw)
            mode = st["mode"]
            if mode in ("off", "released"):
                return st
            t = st["target"]
            if mode in ("armed", "cutting") and all(isinstance(t[k], str) for k in TARGET):
                if mode == "cutting":
                    return st
                start, end = st["start"], st["deadline"]
                if isinstance(st["boot"], str) and is_number(start) and is_number(end) \
                        and start <= end <= start + self.cfg["max_total_min"] * 60 + 1:
                    return st
        except (ValueError, KeyError, TypeError):
            pass
        return {"mode": "bad"}

    def due(self, st):
        """Why the bus must be cut now, or None."""
        mode = st["mode"]
        if mode == "bad":
            return "the state file is damaged"
        if mode == "none" and self.live:
            return "the state file of a live run is gone"
        if mode == "cutting":
            return "finishing a cut (%s)" % st.get("reason")
        if mode == "armed":
            if st["boot"] != boot_id():
                return "this Pi restarted during the run"
            if boottime() >= st["deadline"]:
                return "the run passed its time limit"
        return None

    def beat_age(self):
        """Seconds since the guard's last heartbeat; infinite if there is none from this boot."""
        try:
            with open(self.beat) as f:
                b = json.load(f)
            return boottime() - b["t"] if b["boot"] == boot_id() else math.inf
        except (OSError, ValueError, KeyError, TypeError):
            return math.inf

    def need_guard(self):
        if not self.beat_age() < self.cfg["guard_stale_s"]:
            raise BusError("the guard is not running: start shield-bus-guard first, or nothing would cut a long run")

    def need_send(self):
        if not self.cfg["allow_send"]:
            raise BusError("allow_send is false in the config: nothing sent")

    def console(self):
        return Console(self.cfg, self.cfg["allow_send"])

    # --- the shield's Pi -------------------------------------------------------------------
    def ssh(self, dut, command):
        try:
            return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", dut, command],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=self.cfg["ssh_s"]).returncode == 0
        except subprocess.TimeoutExpired:
            return False

    def halt_dut(self, dut, booted_within=None):
        """Clean shutdown, so a cut does not hit a mounted SD card. booted_within: only if up for less than this (s)."""
        check = "" if booted_within is None else "awk '{exit !($1 < %d)}' /proc/uptime && " % booted_within
        return self.ssh(dut, check + "sudo -n systemctl --no-block poweroff")

    def dut_answers(self):
        """True if anything answers at the shield's address, whether or not SSH lets us in."""
        try:
            socket.create_connection((self.cfg["dut"].split("@")[1], 22), timeout=4).close()
            return True
        except ConnectionRefusedError:
            return True
        except OSError:
            return False

    def need_dut_off(self):
        if self.dut_answers():
            raise BusError("%s is up: halt it first, a bridge commit cuts its power" % self.cfg["dut"])

    # --- the schedule found before the first change ------------------------------------------
    def original(self):
        return os.path.join(self.cfg["state_dir"], "original_%s.json" % self.cfg["bridge"])

    def save_original(self, con):
        if os.path.exists(self.original()):
            return
        keys = {k: con.get_key(k) for k in (CONTROL, INTERVAL, DURATION)}
        if None in keys.values():
            raise BusError("the bridge did not report its schedule: %s" % keys)
        if keys == {CONTROL: 1, INTERVAL: self.cfg["off_interval_ms"], DURATION: self.cfg["off_duration_ms"]}:
            self.say("the bridge is already on this script's off schedule: nothing to keep for restore")
            return
        self._save(self.original(), keys)
        self.say("schedule before the first change (kept for restore): %s" % keys)

    def restore(self, always_on=False):
        self.need_send()
        with self.lock():
            if self.state()["mode"] not in ("off", "released", "none"):
                raise BusError("a run is armed or being cut: use off first")
            self.need_dut_off()
            try:
                with open(self.original()) as f:
                    keys = json.load(f)
            except FileNotFoundError:
                raise BusError("no saved schedule for bridge %s" % self.cfg["bridge"])
            if not keys[CONTROL] and not always_on:
                raise BusError("the earlier schedule was ALWAYS ON, with nothing to cut it: "
                               "add --always-on if that is what you want")
            con = self.console()
            for k in (INTERVAL, DURATION, CONTROL):
                con.set_key(k, keys[k])
            mark = con.commit()
            if keys[CONTROL]:
                self._wait_off(con, mark)
            elif not con.wait(mark, held_on, self.cfg["on_s"]):
                raise BusError("the restored schedule was not confirmed: the saved copy is kept, run restore again")
            self._save(self.path, {"mode": "released"})
            os.remove(self.original())
        self.say("restored %s. The guard leaves the bus alone now: %s" % (keys, (
            "every scheduled window ends in a hard cut, so unplug the shield's Pi from this bus") if keys[CONTROL]
            else "THE BUS STAYS ON with no time limit"))

    # --- actions ---------------------------------------------------------------------------
    def on(self, minutes):
        self._minutes(minutes)
        self.need_send()
        self.need_guard()
        v = os.statvfs(self.cfg["log_root"])
        if v.f_bavail * v.f_frsize < self.cfg["min_free_mb"] * 1e6:
            raise BusError("less than %g MB free: a full disk would stop the monitor" % self.cfg["min_free_mb"])
        with self.lock():
            if self.state()["mode"] in ("armed", "cutting", "bad"):
                raise BusError("a run is already armed or being cut: use extend or off")
            if self.state()["mode"] == "off" and self._last_bus() == "1":
                raise BusError("a scheduled wake is under way and the shield's Pi may be booting: try again in 3 min")
            self.need_dut_off()
            con = self.console()
            self.save_original(con)
            now = boottime()
            st = {"mode": "armed", "boot": boot_id(), "start": now, "deadline": now + minutes * 60,
                  "target": {k: self.cfg[k] for k in TARGET}}
            # Armed before anything changes: if a later step fails, the guard still cuts the bus
            self.armed = st
            self._save(self.path, st)
            con.set_key(CONTROL, 0)
            if self.state() != st or self.due(st):
                raise BusError("the run was cut while starting: nothing committed")
            if not con.wait(con.commit(), held_on, self.cfg["on_s"]):
                raise BusError("the bus was not confirmed on; the guard will cut it at the deadline (or run off)")
        self.say("bus on, cut in %g min unless extended" % minutes)

    def extend(self, minutes):
        self._minutes(minutes)
        self.need_guard()
        with self.lock():
            st = self.state()
            if st["mode"] != "armed" or self.due(st):
                raise BusError("no live run to extend")
            deadline = boottime() + minutes * 60
            if deadline > st["start"] + self.cfg["max_total_min"] * 60:
                raise BusError("a run may last %g min in total" % self.cfg["max_total_min"])
            self._save(self.path, dict(st, deadline=deadline))
        self.say("cut in %g min" % minutes)

    def _minutes(self, minutes):
        if not 0 < minutes <= self.cfg["max_total_min"]:
            raise BusError("--minutes must be above 0 and at most %g" % self.cfg["max_total_min"])

    def release(self):
        with self.lock():
            if self.state()["mode"] not in ("off", "released", "none"):
                raise BusError("a run is armed or being cut: use off first")
            self._save(self.path, {"mode": "released"})
        self.say("released: the guard leaves the shield's Pi alone until the next run")

    def off(self, only=None):
        """only: a run's state as armed; nothing is cut when that run is over or another one is live."""
        st = self.state()
        if st["mode"] not in ("armed", "cutting") and not only:
            self.need_send()
        self.cut("asked for", only=only)

    def same_run(self, st, run):
        return st["mode"] in ("armed", "cutting") and [st.get("boot"), st.get("start")] == [run["boot"], run["start"]]

    def cut(self, reason, guard=False, only=None):
        with self.lock(force=guard):
            st = self.state()  # again under the lock: an extend or a finished cut may have come first
            if guard and not self.due(st):
                return
            if only and not self.same_run(st, only):
                return
            if st["mode"] == "off" and self._last_bus() == "0":
                self.say("already off")
                return
            # An armed run carries its own target and the right to be cut, whatever the config says by now
            target = st.get("target") or self.live
            con = Console(dict(self.cfg, **(target or {})), bool(target) or self.cfg["allow_send"])
            cfg = con.cfg
            if not all(cfg.get(k) for k in TARGET):
                raise BusError("no usable config and no saved run: cannot tell which Spotter to cut")
            cutting = {"mode": "cutting", "reason": reason, "target": {k: cfg[k] for k in TARGET},
                       "boot": st.get("boot"), "start": st.get("start")}
            run = [st.get("boot"), st.get("start")]
            if self._blind_cut_worked(con, st, run):
                self._cut_done(reason)
                return
            self.say("cutting the bus: %s" % reason)
            self._try_save(cutting)
            before, mark = con.mark(), None
            if self.halt_dut(cfg["dut"]):
                self._settle(con, before)
            else:
                self.say("the shield's Pi did not take a shutdown: cutting anyway")
            if not guard and st["mode"] != "armed":  # an armed run saved it before it started
                try:
                    self.save_original(con)
                except (BusError, OSError) as e:
                    self.say("earlier schedule not saved: %s" % e)
            for key, value in ((INTERVAL, cfg["off_interval_ms"]), (DURATION, cfg["off_duration_ms"])):
                try:
                    con.set_key(key, value)
                except BusError as e:
                    self.say("%s; cutting with the old value" % e)
            try:
                con.set_key(CONTROL, 1)
            except BusError:
                if printed(con.since(before)):
                    raise
                # Seen on SPOT-33507C, 2026-12-23: it printed nothing but took a `reset`. Without the commit nothing would
                # be cut, so send it unread. Every commit holds the bus on for another ~120 s, so not again at once.
                # Any line the port did not take raises here: no commit, or no record, and the guard tries again
                self.say("the Spotter prints nothing: sending the cut without a read-back")
                for key, value in ((INTERVAL, cfg["off_interval_ms"]), (DURATION, cfg["off_duration_ms"]), (CONTROL, 1)):
                    con.send_proven("bridge cfg set %s s u %s %d" % (cfg["bridge"], key, value))
                    time.sleep(cfg["set_s"])
                mark = con.send_proven("bridge cfg commit %s s" % cfg["bridge"])
                self.blind = {"boot": boot_id(), "t": boottime(), "mark": mark, "run": run}
                self._try_save(dict(cutting, blind=self.blind))
            self._wait_off(con, mark or con.commit())
            self._cut_done(reason)

    def _settle(self, con, mark):
        cfg, t0 = con.cfg, time.monotonic()
        time.sleep(cfg["settle_s"])
        while True:
            got = [abs(float(m[2])) * 1000 for m in (READING.search(x) for x in con.since(mark) if cfg["bridge"] in x) if m]
            if not got or got[-1] <= cfg["pi_off_ma"]:
                return
            if time.monotonic() - t0 >= cfg["settle_max_s"]:
                self.say("bus current still %.0f mA %.0f s after the shutdown command: cutting anyway" % (got[-1], cfg["settle_max_s"]))
                return
            time.sleep(min(1, POLL_S * 10))

    def _cut_done(self, reason):
        self.live = self.blind = None
        if not self._try_save({"mode": "off", "reason": reason}):
            try:
                self.done = self._raw()
            except OSError:
                self.done = UNREADABLE
        self.say("bus off")

    def _blind_cut_worked(self, con, st, run):
        """After a cut sent to a silent console: True once it prints that the bus is off, False when the cut must be sent
        (again). In between it raises: the cut may have worked, and sending it again would power the bus for ~2 min."""
        b = st.get("blind") or (self.blind if self.blind and self.blind["run"] == run else None)
        if not b:
            return False
        try:
            lines, age = con.since(b["mark"]), boottime() - b["t"] if b["boot"] == boot_id() else math.inf
        except (KeyError, TypeError, ValueError, OSError):
            return False
        if printed(lines):
            return is_off(lines)
        if age < self.cfg["blind_s"]:
            self.halt_dut(con.cfg["dut"])  # a scheduled wake may have booted it
            raise BusError("BUS NOT CONFIRMED OFF: the cut was sent %.0f min ago, the Spotter's console prints nothing"
                           % (age / 60))
        return False

    def _wait_off(self, con, mark):
        """After a commit to a schedule: the bus comes on for ~120 s and boots the Pi, so halt it, then see the bus off."""
        end = time.monotonic() + con.cfg["cut_s"]
        halted = False
        while not is_off(con.since(mark)):
            if time.monotonic() > end:
                raise BusError("BUS NOT CONFIRMED OFF after %g s" % con.cfg["cut_s"])
            halted = halted or self.halt_dut(con.cfg["dut"])
            time.sleep(min(1.0, con.cfg["guard_tick_s"]))

    def _try_save(self, st):
        """A full or read-only disk must not stop a cut."""
        try:
            self._save(self.path, st)
            return True
        except OSError as e:
            self.say("could not save the state: %s" % e)
            return False

    def _last_bus(self):
        con = self.console()
        logs = con._logs()[-2:]  # two days: the 00:00 UTC wake can be logged at the end of the day before
        return bus_state(con.since((logs[0], 0))) if logs else None

    def guard(self, stop=lambda: False, reload=None):
        """Service loop. Whatever goes wrong is printed (journal) and the loop goes on: a cut is retried until confirmed."""
        self.retry_at, self.mark, self.wake = 0, None, None
        while not stop():
            try:
                self._tick(reload)
            except Exception as e:  # the one loop that must not die
                self.say("GUARD: %s: %s" % (type(e).__name__, e))
            time.sleep(self.cfg["guard_tick_s"])

    def _heartbeat(self):
        try:
            self._save(self.beat, {"boot": boot_id(), "t": boottime()})
        except OSError as e:
            self.say("GUARD: no heartbeat: %s" % e)

    def _tick(self, reload):
        self._heartbeat()
        if reload:
            try:
                self.cfg = dict(reload(), state_dir=self.cfg["state_dir"])
            except (BusError, OSError, ValueError) as e:
                self.say("GUARD: config not usable, keeping the last one: %s" % e)
        st = self.state()
        if st["mode"] in ("armed", "cutting"):
            self.live = st["target"]
            self.done = None  # that memory was for an earlier run
        elif st["mode"] in ("off", "released"):
            self.live = self.blind = None
        reason = self.due(st)
        if reason:
            if time.monotonic() >= self.retry_at:
                self.retry_at = time.monotonic() + self.cfg["retry_s"]
                try:
                    self.cut(reason, guard=True)
                finally:
                    self._heartbeat()  # a cut, or the wait for another command's cut, takes minutes
                self.retry_at = 0
        elif st["mode"] == "off":
            self._halt_after_wake()
        else:
            self.mark = self.wake = None

    def _halt_after_wake(self):
        """A scheduled wake boots the shield's Pi: shut it down before the window ends. A Pi that was up before the
        wake runs from another supply and is left alone."""
        con = self.console()
        new = con.mark()
        bus = bus_state(con.since(self.mark or new))
        self.mark = new
        if bus == "1":
            self.wake = boottime()
        elif bus == "0":
            self.wake = None
        if self.wake:
            # 30 s: the guard may see the wake this much late (tick + a slow ssh)
            up = boottime() - self.wake
            if self.halt_dut(self.cfg["dut"], booted_within=up + 30):
                self.say("GUARD: scheduled wake: shut the shield's Pi down, %.0f s after the bus came on" % up)

    def status(self):
        st, age = self.state(), self.beat_age()
        if age < self.cfg["guard_stale_s"]:
            self.say("guard: running")
        elif st["mode"] == "cutting" and age < self.lock_time():
            self.say("guard: last heartbeat %.0f s ago, normal up to %.0f s while a cut is under way"
                     % (age, self.lock_time()))
        else:
            self.say("guard: NOT RUNNING")
        line = "run: %s" % st["mode"]
        if st["mode"] == "armed":
            line += ", " + (self.due(st) or "%.1f min left" % ((st["deadline"] - boottime()) / 60))
        if st.get("blind"):
            line += ", sent to a silent console, NOT CONFIRMED"
        self.say(line)
        self.say("bus (last console line): %s" % {"1": "on", "0": "off"}.get(self._last_bus(), "unknown"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=os.path.join(HERE, "spotter_bus.json"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("on", "extend"):
        sub.add_parser(name).add_argument("--minutes", type=float, required=True)
    for name in ("off", "release", "status", "guard"):
        sub.add_parser(name)
    sub.add_parser("restore").add_argument("--always-on", action="store_true",
                                           help="allow going back to a bus that nothing cuts")
    a = ap.parse_args(argv)
    say = lambda s: print(s, flush=True)
    try:
        if a.cmd == "guard":
            try:
                cfg = load_config(a.config)
            except (BusError, OSError, ValueError) as e:
                say("GUARD: config not usable yet: %s" % e)
                cfg = dict(DEFAULTS)  # still able to cut a saved run, which carries its own target
            Bus(cfg, say).guard(reload=lambda: load_config(a.config))
        else:
            bus = Bus(load_config(a.config), say)
            getattr(bus, a.cmd)(**{k: v for k, v in vars(a).items() if k in ("minutes", "always_on")})
    except (BusError, OSError, ValueError) as e:
        print("spotter_bus: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
