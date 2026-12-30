#!/usr/bin/env python3
"""One unattended shieldtest run: Spotter bus on, stages 1-5 on the shield's Pi, results fetched, bus off.

Runs on the Pi with the Spotter, next to spotter_bus.py and its guard, which cuts the bus if this script dies:

    nohup python3 run_board.py --board NS-01 --minutes 30 > run.out 2>&1 &
    python3 run_board.py --board 0037 --bare --power-bm1     nothing fitted on the shield, Spotter on BM1 (J10)
    python3 run_board.py --board 0037 --soak --minutes 120   no stages: full-speed Bristlemouth traffic (bm/bench.py soak)
    python3 run_board.py --board NS-01 --sim     dry run on the shield's Pi (own supply, no shield): the bus is not used

A board may run only if its id is in "boards_ok" in spotter_bus.json: that means its first power (stage 0) passed on the
current-limited bench supply. The Spotter's own current readings (every 10 s) are watched all through a run; one above
max_bus_ma stops the test and cuts the bus. That is a slow check, not a current limit: the bridge still holds the bus on
for about 2 min after a cut starts.
"""
import argparse
import json
import os
import re
import signal
import statistics
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback

import spotter_bus as sb

DEFAULTS = {
    "boards_ok": [],
    "dut_repo": "nereus_Pi_shield_ADIN2111",                         # both relative to the shield Pi's home
    "dut_data": "NereusData/nereus_Pi_shield_ADIN2111/bringup",
    "results_dir": os.path.expanduser("~/NereusData/nereus_Pi_shield_ADIN2111/bringup"),
    "boot_s": 240,         # power on to SSH
    "idle_s": 45,          # length of the Q12 reading, once the Pi has booted
    "fetch_s": 120,        # kept free before the deadline for fetching results and halting the Pi
    "silent_s": 60,        # longest gap in the Spotter's readings: without its console nothing can cut the bus
    "min_battery_v": 3.7,  # --soak: end the run below this
    "battery_s": 600,      # --soak: how often the Spotter's battery is read (`sensors`, which only prints)
    "max_bus_ma": 400,     # bringup/README.md: supply limit from stage 0c on
}
TICK_S = 1.0
BOARD = r"NS-(0[1-9]|1\d|20)|\d{4}"  # or the number on the board's label, such as 0037


BATTERY = re.compile(r"BATT_V\W+(-?\d+\.\d+)")


class RunError(Exception):
    pass


def load(path):
    cfg = sb.load_config(path)
    run = dict(DEFAULTS, **{k: cfg[k] for k in DEFAULTS if k in cfg})
    for k, default in DEFAULTS.items():
        v = run[k]
        if isinstance(default, list):
            ok = isinstance(v, list) and all(isinstance(x, str) and re.fullmatch(BOARD, x) for x in v)
        elif isinstance(default, str):
            ok = isinstance(v, str) and re.fullmatch(r"[\w./-]+", v)  # goes into a remote shell command
        else:
            ok = sb.is_number(v) and v > 0
        if not ok:
            raise RunError("%s: bad value for %r: %r" % (path, k, v))
    return cfg, run


def readings_ma(lines, bridge):
    return [abs(float(m.group(2))) * 1000 for m in (sb.READING.search(x) for x in lines if bridge in x) if m]


class Run:
    def __init__(self, cfg, run, board, stages=("1", "5"), sim=False, bus=None, say=print, bare=False, power_bm1=False, soak=False):
        self.soak, self.watch_battery, self.battery_at, self.no_battery = soak, False, 0, 0
        self.cfg, self.run, self.board, self.stages, self.sim, self.say = cfg, run, board, stages, sim, say
        self.extra = (" --bare --no-qwiic" if bare else " --fitted") + (" --power-bm1" if power_bm1 else "")
        self.bus = bus or sb.Bus(cfg, say)
        self.mark = None          # console position at power on
        self.over = None          # the reading that went over max_bus_ma
        self.look_at = 0
        self.seen, self.seen_at = 0, 0    # readings since power on, and when the last one came

    # --- the shield's Pi -------------------------------------------------------------------
    def ssh_args(self, command):
        return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=10",
                "-o", "ServerAliveCountMax=6", self.cfg["dut"], command]

    def remote(self, command, timeout, echo=False):
        """Run a command there; stopped early when the bus current goes over the limit."""
        p = subprocess.Popen(self.ssh_args(command), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, errors="replace")
        out = []

        def read():
            for line in p.stdout:
                out.append(line)
                if echo:
                    self.say("  " + line.rstrip())
        t = threading.Thread(target=read, daemon=True)
        t.start()
        end = time.monotonic() + timeout
        try:
            while p.poll() is None:
                self.check_current()
                if self.watch_battery:
                    self.check_battery()
                if time.monotonic() > end:
                    raise RunError("no answer from %s in %g s: %s" % (self.cfg["dut"], timeout, command))
                time.sleep(min(TICK_S, 0.2))
        finally:
            if p.poll() is None:
                p.kill()
            p.wait()
            t.join(2)
            if not t.is_alive():  # closing it while the reader waits on it would hang
                p.stdout.close()
        return p.returncode, "".join(out)

    def wait_up(self):
        end = time.monotonic() + self.run["boot_s"]
        while time.monotonic() < end:
            self.check_current()
            try:
                if self.remote("true", 15)[0] == 0:
                    return
            except RunError:
                self.check_current()  # an over-current must not be taken for a Pi that is still booting
            time.sleep(TICK_S)
        raise RunError("%s did not come up within %g s of power on" % (self.cfg["dut"], self.run["boot_s"]))

    # --- the Spotter's current readings ------------------------------------------------------
    def lines(self):
        return self.bus.console().since(self.mark) if self.mark else []

    def check_current(self):
        if self.over is None and time.monotonic() >= self.look_at:
            self.look_at = time.monotonic() + TICK_S  # reading the log is work on a Zero 2 W
            got = readings_ma(self.lines(), self.cfg["bridge"])
            if self.mark and len(got) == self.seen and time.monotonic() - self.seen_at > self.run["silent_s"]:
                raise RunError("no reading from the Spotter for %g s: its console may be dead, and then nothing can cut "
                               "the bus" % self.run["silent_s"])
            if len(got) != self.seen:
                self.seen, self.seen_at = len(got), time.monotonic()
            high = [x for x in got if x > self.run["max_bus_ma"]]
            self.over = high[0] if high else None
        if self.over is not None:
            raise RunError("bus current %.0f mA is above max_bus_ma %g" % (self.over, self.run["max_bus_ma"]))

    def check_battery(self):
        """A soak runs for hours, at night without the Spotter's solar input."""
        if time.monotonic() < self.battery_at:
            return
        self.battery_at = time.monotonic() + self.run["battery_s"]
        con = self.bus.console()
        try:
            got = con.wait(con.send("sensors"), lambda ls: [m[1] for m in map(BATTERY.search, ls) if m], self.cfg["reply_s"])
        except sb.BusError as e:
            self.say("battery not read: %s" % e)
            got = None
        self.no_battery = 0 if got else self.no_battery + 1
        if self.no_battery > 1:
            raise RunError("the Spotter did not answer `sensors` twice: its battery can't be watched")
        if got:
            self.say("Spotter battery %s V" % got[-1])
            if float(got[-1]) < self.run["min_battery_v"]:
                raise RunError("Spotter battery %s V is below min_battery_v %g" % (got[-1], self.run["min_battery_v"]))

    def idle_current(self):
        """Median over idle_s with the Pi booted: the Q12 reading (supply current, Pi on)."""
        mark, end = self.bus.console().mark(), time.monotonic() + self.run["idle_s"]
        while time.monotonic() < end:
            self.check_current()
            time.sleep(TICK_S)
        got = readings_ma(self.bus.console().since(mark), self.cfg["bridge"])
        if len(got) < 3:
            raise RunError("only %d current readings from the Spotter in %g s" % (len(got), self.run["idle_s"]))
        return statistics.median(got)

    # --- the run ---------------------------------------------------------------------------
    def shieldtest(self, args, prefix=""):
        return "cd %s/bringup && %spython3 -m shieldtest %s" % (self.run["dut_repo"], prefix, args)

    def test(self, seconds):
        """Run the stages; returns the name of the run's folder."""
        args = "run --board %s --from %s --to %s%s --no-tty" % ((self.board,) + tuple(self.stages) + (self.extra,))
        if not self.board.startswith("NS-"):
            args += " --any-id"
        if self.sim:
            args += " --sim --auto-answer"
        code, out = self.remote(self.shieldtest(args, "sudo -n timeout -k 30 %d " % seconds), seconds + 45, echo=True)
        started = re.search(r"^Board %s, stages .*, log \S*/([\w-]+)$" % self.board, out, re.M)
        if code not in (0, 1) or not started:  # 255 = ssh lost, 124 / 137 = out of time
            raise RunError("the test did not run to its end (exit %d); what there is, is on %s" % (code, self.cfg["dut"]))
        return started.group(1)

    def soak_run(self, seconds):
        """Traffic for the time there is; the results stay on the shield's Pi, the lines come here as they are made."""
        minutes = int((seconds - 60) // 60)
        self.watch_battery = True
        code, out = self.remote("cd %s && sudo -n timeout -k 30 %d bm/bench.py soak --minutes %d --board %s"
                                % (self.run["dut_repo"], seconds, minutes, self.board), seconds + 45, echo=True)
        if code not in (0, 1) or "SOAK " not in out:
            raise RunError("the soak did not run to its end (exit %d); what there is, is on %s" % (code, self.cfg["dut"]))
        return code == 0

    def fetch(self, run_dir):
        """Copy the board's folder here (tar over SSH, so nothing extra is needed on either Pi). Returns this run's."""
        data = self.run["dut_data"] + ("/sim" if self.sim else "")
        dest = os.path.join(self.run["results_dir"], "sim") if self.sim else self.run["results_dir"]
        os.makedirs(dest, exist_ok=True)
        with tempfile.TemporaryFile(dir=dest) as f:
            p = subprocess.Popen(self.ssh_args("tar -C %s -cf - %s" % (data, self.board)), stdin=subprocess.DEVNULL, stdout=f)
            end = time.monotonic() + self.run["fetch_s"] / 2
            try:
                while p.poll() is None:
                    self.check_current()
                    if time.monotonic() > end:
                        raise RunError("copying the results took more than %g s; they are still on %s"
                                       % (self.run["fetch_s"] / 2, self.cfg["dut"]))
                    time.sleep(min(TICK_S, 0.2))
            finally:
                if p.poll() is None:
                    p.kill()
                p.wait()
            if p.returncode:
                raise RunError("results not fetched, tar ended with %d; they are still on %s"
                               % (p.returncode, self.cfg["dut"]))
            f.seek(0)
            with tarfile.open(fileobj=f) as t:
                t.extractall(dest, filter="data")
        return os.path.join(dest, self.board, run_dir)

    def summary(self, folder):
        """Print this run's stages; True if it passed."""
        with open(os.path.join(folder, "results.json")) as f:
            res = json.load(f)
        for k, s in res["stages"].items():
            self.say("stage %s: %s%s" % (k, s["status"], "  failed: " + ", ".join(s["failed"]) if s["failed"] else ""))
        return res["status"] == "PASS"

    def seconds_left(self):
        st = self.bus.state()
        if st["mode"] != "armed" or not self.bus.same_run(st, self.bus.armed):
            raise RunError("this run is no longer armed: it was cut or ended with off")
        return st["deadline"] - sb.boottime() - self.run["fetch_s"]

    def go(self, minutes):
        """True if the board passed. Every way out cuts the bus, but only this run's."""
        if self.sim:
            if self.soak:
                raise RunError("--soak has no simulated run")
            self.wait_up()
            return self.summary(self.fetch(self.test(600)))
        if self.board not in self.run["boards_ok"]:
            raise RunError("%s is not in boards_ok: its first power (stage 0) goes on the bench supply, not the Spotter"
                           % self.board)
        if minutes * 60 <= self.run["boot_s"] + self.run["idle_s"] + self.run["fetch_s"] + 60:
            raise RunError("--minutes %g leaves no time for the test" % minutes)
        self.mark = self.bus.console().mark()
        passed = error = None
        try:
            passed = self.powered(minutes)
        except BaseException as e:  # Stopped included: kept for after the cut
            error = e
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)  # a second Ctrl-C must not stop the cut
        if self.bus.armed:
            try:
                self.bus.off(only=self.bus.armed)
            except Exception as e:
                raise RunError("%sTHE CUT FAILED, the guard keeps trying: %s" % ("%s; " % error if error else "", e)) from error
        if error:
            raise error
        self.look_at = 0
        self.check_current()  # readings that came in after the test
        return passed

    def powered(self, minutes):
        self.bus.on(minutes)
        self.seen_at = time.monotonic()
        self.wait_up()
        q12 = self.idle_current()
        self.say("bus current, Pi idle: %.0f mA" % q12)
        if self.soak:
            left = self.seconds_left()
            if left < 180:
                raise RunError("only %.0f s left for the soak" % left)
            return self.soak_run(int(left))
        code, out = self.remote(self.shieldtest('record --board %s --key Q12 --value %.1f --source "spotter console"'
                                                % (self.board, q12)), 60)
        if code:
            raise RunError("could not record Q12: %s" % out.strip())
        left = self.seconds_left()
        if left < 60:
            raise RunError("only %.0f s left for the test" % left)
        folder = self.fetch(self.test(int(left)))
        name = "bus_%s.log" % time.strftime("%Y-%m-%dT%H-%M-%S", time.gmtime())
        with open(os.path.join(folder, name), "w") as f:
            f.write("".join(x + "\n" for x in self.lines() if self.cfg["bridge"] in x or "Bridge bus power" in x))
        return self.summary(folder)


class Stopped(BaseException):
    """A signal. Not an Exception, so that no retry loop takes it for a Pi that is not up yet."""


def interrupted(signum, frame):
    raise Stopped("stopped by signal %d" % signum)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=os.path.join(sb.HERE, "spotter_bus.json"))
    ap.add_argument("--board", required=True)
    ap.add_argument("--minutes", type=float, default=30, help="longest the bus stays on")
    ap.add_argument("--from", dest="first", choices=list("12345"), default="1")
    ap.add_argument("--to", dest="last", choices=list("12345"), default="5")
    ap.add_argument("--sim", action="store_true", help="dry run on the shield's Pi with a simulated board; no bus power")
    ap.add_argument("--bare", action="store_true", help="nothing on J3, J5, J7, J8: what needs a load is recorded not tested")
    ap.add_argument("--power-bm1", action="store_true", help="the Spotter is on BM1 (J10), where the INA232 sees no current")
    ap.add_argument("--soak", action="store_true", help="full-speed traffic for the whole time instead of the stages")
    a = ap.parse_args(argv)
    say = lambda s: print(s, flush=True)
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(s) != signal.SIG_IGN:  # nohup ignores SIGHUP: leave it so
            signal.signal(s, interrupted)
    try:
        if not re.fullmatch(BOARD, a.board):
            raise RunError("board id %r: use NS-01 .. NS-20 or the 4 digits on its label" % a.board)
        cfg, run = load(a.config)
        passed = Run(cfg, run, a.board, (a.first, a.last), a.sim, say=say, bare=a.bare, power_bm1=a.power_bm1, soak=a.soak).go(a.minutes)
        say("RUN %s: %s" % (a.board, "PASS" if passed else "NOT PASSED"))
        return 0 if passed else 1
    except (Stopped, RunError, sb.BusError) as e:
        print("run_board: %s" % e, file=sys.stderr, flush=True)
    except Exception:  # anything unexpected is a failed run (2), never "a stage did not pass" (1)
        traceback.print_exc()
    return 2


if __name__ == "__main__":
    sys.exit(main())
