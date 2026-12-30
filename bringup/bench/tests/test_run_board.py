"""run_board.py against the simulated Spotter; `ssh` and `sudo` are stand-ins that run the command on this machine."""
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_spotter_bus as base  # noqa: E402
import mac_standin  # noqa: E402
import run_board as rb  # noqa: E402
import spotter_bus as sb  # noqa: E402

BRINGUP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SSH = """#!/bin/sh
[ -e "$FAKE_HOME/up" ] || exit 255
for last; do :; done
export HOME="$FAKE_HOME" SHIELDTEST_DATA="$FAKE_HOME/data"
case "$last" in tar*) sleep "${TAR_S:-0}";; esac
cd "$FAKE_HOME" && exec sh -c "$last"
"""
SUDO = """#!/bin/sh
[ "$1" = "-n" ] && shift
exec "$@"
"""
# Stands in for the app on a real board: notes its arguments, takes a while, leaves a latest.json
STUB = """import json, os, sys, time
home = os.environ["HOME"]
with open(home + "/calls", "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] == "run":
    board = sys.argv[sys.argv.index("--board") + 1]
    print("Board %s, stages 1,2, log %s/data/%s/new_s1-5" % (board, home, board), flush=True)
    time.sleep(float(os.environ.get("STUB_S", "0.1")))
    if "STUB_EXIT" in os.environ:
        sys.exit(int(os.environ["STUB_EXIT"]))
    os.makedirs(home + "/data/" + board + "/new_s1-5", exist_ok=True)
    fail = os.environ.get("STUB_FAIL")
    status = "FAIL" if fail else "PASS"
    with open(home + "/data/" + board + "/new_s1-5/results.json", "w") as f:
        json.dump({"status": status, "stages": {"1": {"status": status, "failed": ["S1_x"] if fail else []}}}, f)
    sys.exit(1 if fail else 0)
"""


class TestRunBoard(base.TestBus):
    def setUp(self):
        super().setUp()
        t = self.tmp.name
        self.home, tools = os.path.join(t, "home"), os.path.join(t, "tools")
        os.makedirs(tools)
        os.makedirs(os.path.join(self.home, "repo/bringup"))
        for name, text in (("ssh", SSH), ("sudo", SUDO)) + mac_standin.TOOLS:
            with open(os.path.join(tools, name), "w") as f:
                f.write(text)
            os.chmod(os.path.join(tools, name), 0o755)
        with open(os.path.join(self.home, "repo/bringup/shieldtest.py"), "w") as f:
            f.write(STUB)
        env = mock.patch.dict(os.environ, {"PATH": tools + ":" + os.environ["PATH"], "FAKE_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        tick = mock.patch.object(rb, "TICK_S", 0.02)
        tick.start()
        self.addCleanup(tick.stop)
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):  # off() ignores them for the rest of the process
            self.addCleanup(signal.signal, s, signal.getsignal(s))
        self.run_cfg = dict(rb.DEFAULTS, boards_ok=["NS-01"], dut_repo="repo", dut_data="data",
                            results_dir=os.path.join(t, "results"), boot_s=2, idle_s=0.3, fetch_s=4)
        self.ma, self.feeding = 88.0, True
        self.feeder = threading.Thread(target=self.feed, daemon=True)
        self.feeder.start()

    def tearDown(self):
        self.feeding = False
        self.feeder.join(5)
        super().tearDown()

    def feed(self):
        """The Spotter's current readings, and the shield's Pi booting whenever the bus is held on."""
        while self.feeding:
            on = self.spot.keys[sb.CONTROL] == 0
            self.spot.log("1.0 %s, power | tick: 1, rtc: x, addr: 65, voltage: 23.9, current: %.4f"
                          % (base.NODE, self.ma / 1000 if on else 0))
            if on and not getattr(self, "dead", False):
                open(os.path.join(self.home, "up"), "w").close()
            time.sleep(0.03)

    def runner(self, **change):
        return rb.Run(self.cfg, dict(self.run_cfg, **change), "NS-01", bus=self.bus, say=self.said.append)

    def calls(self):
        try:
            with open(os.path.join(self.home, "calls")) as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def commits(self):
        return len([x for x in self.spot.sent if "commit" in x])

    def test_whole_run(self):
        self.start_guard()
        self.assertTrue(self.runner().go(3))
        self.assertIn("record --board NS-01 --key Q12 --value 88.0 --source spotter console", self.calls())
        self.assertIn("run --board NS-01 --from 1 --to 5 --fitted --no-tty", self.calls())
        self.assertIn("stage 1: PASS", self.said)
        files = os.listdir(os.path.join(self.run_cfg["results_dir"], "NS-01/new_s1-5"))
        self.assertIn("results.json", files)
        self.assertTrue([x for x in files if x.startswith("bus_")])
        self.assertEqual(self.bus.state()["mode"], "off")
        self.assertEqual(self.spot.keys[sb.CONTROL], 1)

    def test_bare_board_on_bm1_by_its_label(self):
        self.start_guard()
        r = rb.Run(self.cfg, dict(self.run_cfg, boards_ok=["0037"]), "0037", bus=self.bus, say=self.said.append,
                   bare=True, power_bm1=True)
        self.assertTrue(r.go(3))
        self.assertIn("run --board 0037 --from 1 --to 5 --bare --no-qwiic --power-bm1 --no-tty --any-id", self.calls())

    def test_soak(self):
        self.start_guard()
        os.makedirs(os.path.join(self.home, "repo/bm"))
        p = os.path.join(self.home, "repo/bm/bench.py")
        with open(p, "w") as f:
            f.write("#!/bin/sh\necho \"$@\" >> $FAKE_HOME/calls\nsleep ${STUB_S:-0}\necho SOAK 2 of 2 min\nexit ${STUB_FAIL:-0}\n")
        os.chmod(p, 0o755)
        handle = self.spot.handle
        self.volts = "4.072"
        self.spot.handle = lambda line: (handle(line) if line != "sensors" else
                                         self.volts and self.spot.log("BATT_V: %s SOLAR_I: 0.405" % self.volts))
        r = self.runner()
        r.soak = True
        self.assertTrue(r.go(4))
        self.assertIn("Spotter battery 4.072 V", self.said)
        self.assertRegex(self.calls(), r"soak --minutes [12] --board NS-01")
        self.assertIn("SOAK 2 of 2 min", " ".join(self.said))
        self.assertEqual(self.bus.state()["mode"], "off")

        for volts, why in (("3.61", "below min_battery_v"), (None, "twice")):
            self.volts = volts
            os.remove(os.path.join(self.home, "up"))
            r = self.runner(battery_s=0.05)
            r.soak = True
            with mock.patch.dict(os.environ, STUB_S="20"), self.assertRaisesRegex(rb.RunError, why):
                r.go(4)
            self.assertEqual(self.bus.state()["mode"], "off")

    def test_board_without_a_bench_first_power_is_refused(self):
        self.start_guard()
        with self.assertRaisesRegex(rb.RunError, "boards_ok"):
            self.runner(boards_ok=[]).go(3)
        self.assertEqual(self.spot.sent, [])

    def test_failed_board_still_ends_with_results_and_the_bus_off(self):
        self.start_guard()
        with mock.patch.dict(os.environ, STUB_FAIL="1"):
            self.assertFalse(self.runner().go(3))
        self.assertIn("stage 1: FAIL  failed: S1_x", self.said)
        self.assertEqual(self.bus.state()["mode"], "off")

    def test_pi_that_never_boots(self):
        self.dead = True
        self.start_guard()
        with self.assertRaisesRegex(rb.RunError, "did not come up"):
            self.runner().go(3)
        self.assertEqual(self.bus.state()["mode"], "off")

    def test_high_current_cuts_at_once(self):
        self.start_guard()
        threading.Timer(1.5, lambda: setattr(self, "ma", 650.0)).start()
        t0 = time.monotonic()
        with mock.patch.dict(os.environ, STUB_S="20"), self.assertRaisesRegex(rb.RunError, "650 mA is above"):
            self.runner().go(3)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(self.bus.state()["mode"], "off")

    def test_high_current_while_booting(self):
        self.dead, self.ma = True, 650.0
        self.start_guard()
        with self.assertRaisesRegex(rb.RunError, "650 mA is above"):
            self.runner(boot_s=30).go(5)
        self.assertEqual(self.bus.state()["mode"], "off")

    def test_no_current_readings_stops_the_run(self):
        self.start_guard()
        r = self.runner(idle_s=0.01)
        with self.assertRaisesRegex(rb.RunError, "current readings"):
            r.go(3)
        self.assertEqual(self.calls(), "")
        self.assertEqual(self.bus.state()["mode"], "off")

    # Seen on nereus000, 2026-12-23: the Spotter's console went silent after a reboot of the Pi
    def test_silent_console_stops_the_run(self):
        self.start_guard()
        threading.Timer(1.5, lambda: setattr(self, "feeding", False)).start()
        with mock.patch.dict(os.environ, STUB_S="20"), self.assertRaisesRegex(rb.RunError, "console may be dead"):
            self.runner(silent_s=0.5).go(3)
        self.assertEqual(self.bus.state()["mode"], "off")

    def test_another_live_run_is_left_alone(self):
        self.start_guard()
        self.arm(600)
        with self.assertRaisesRegex(sb.BusError, "already armed"):
            self.runner().go(3)
        self.assertEqual(self.bus.state()["mode"], "armed")
        self.assertEqual(self.commits(), 0)

    def test_guard_cut_during_the_test_is_an_error(self):
        self.start_guard()
        r = self.runner()
        r.test = lambda s: (self.bus._save(self.bus.path, dict(self.bus.state(), deadline=sb.boottime())),
                            self.until_off(), "new_s1-5")[-1]
        with self.assertRaisesRegex(rb.RunError, "still on"):
            r.go(3)
        self.assertEqual(self.commits(), 2)  # one on, one cut: no second cut by the script

    def test_missing_results_are_an_error(self):
        self.start_guard()
        r = self.runner(dut_data="nowhere")
        with self.assertRaisesRegex(rb.RunError, "still on"):
            r.go(3)
        self.assertEqual(self.bus.state()["mode"], "off")

    def test_too_short(self):
        with self.assertRaisesRegex(rb.RunError, "no time"):
            self.runner().go(1)
        self.assertEqual(self.spot.sent, [])

    def start_script(self, **env):
        cfg = os.path.join(self.tmp.name, "c.json")
        with open(cfg, "w") as f:
            json.dump(dict(self.cfg, **dict(self.run_cfg, settle_s=0.01)), f)
        self.start_guard()
        dut = env.pop("prefix", "")
        code = (dut + "import sys; sys.path[:0] = [%r, %r]; import spotter_bus as sb, run_board as rb, mac_standin;"
                "sb.ALLOWED.add('SPOT-TEST');"
                "sb.Bus.dut_answers = lambda s: False; rb.TICK_S = 0.02;"
                "sys.exit(rb.main(['--config', %r, '--board', 'NS-01', '--minutes', '3']))"
                % (os.path.dirname(rb.__file__), os.path.dirname(mac_standin.__file__), cfg))
        p = subprocess.Popen([sys.executable, "-c", code], env=dict(os.environ, **env), stderr=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, text=True)
        return p

    # QE round 1: a run armed by somebody else, before or after this one, is never cut
    def test_only_its_own_run_is_cut(self):
        self.start_guard()
        r = self.runner()

        def replaced(seconds):
            self.bus.off()
            other = self.make()
            other.on(9)
            self.theirs = other.armed
            return "new_s1-5"
        r.test = replaced
        with self.assertRaises(rb.RunError):
            r.go(3)
        self.assertTrue(self.bus.same_run(self.bus.state(), self.theirs))
        self.assertEqual(self.spot.keys[sb.CONTROL], 0)

    def test_run_armed_while_this_one_starts_is_left_alone(self):
        self.start_guard()
        r = self.runner()
        with mock.patch.object(self.bus, "need_guard", lambda: self.arm(600)), self.assertRaisesRegex(sb.BusError, "already armed"):
            r.go(3)
        self.assertEqual(self.bus.state()["mode"], "armed")
        self.assertEqual(self.commits(), 0)

    def test_signal_while_the_pi_boots(self):
        self.dead = True
        p = self.start_script()
        self.until(lambda: self.commits() == 1, 10)
        time.sleep(0.3)
        p.send_signal(signal.SIGTERM)
        self.assertIn("stopped by signal 15", p.communicate(timeout=15)[1])
        self.assertEqual(self.bus.state()["mode"], "off")

    def test_nohup_run_survives_a_hangup(self):
        p = self.start_script(prefix="import signal; signal.signal(signal.SIGHUP, signal.SIG_IGN);", STUB_S="1")
        self.until(lambda: "run --board" in self.calls(), 10)
        p.send_signal(signal.SIGHUP)
        self.assertEqual(p.communicate(timeout=20)[1], "")
        self.assertEqual(p.returncode, 0)

    def test_high_current_while_results_are_copied(self):
        self.start_guard()
        r = self.runner()
        test = r.test
        r.test = lambda s: (test(s), setattr(self, "ma", 900.0))[0]
        t0 = time.monotonic()
        with mock.patch.dict(os.environ, TAR_S="20"), self.assertRaisesRegex(rb.RunError, "900 mA is above"):
            r.go(3)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(self.bus.state()["mode"], "off")

    def test_high_current_after_the_copy_is_not_a_pass(self):
        self.start_guard()
        r = self.runner()
        summary = r.summary
        r.summary = lambda f: (summary(f), setattr(self, "ma", 900.0), time.sleep(0.2))[0]
        with self.assertRaisesRegex(rb.RunError, "900 mA is above"):
            r.go(3)

    def test_lost_ssh_is_not_a_failed_board(self):
        self.start_guard()
        for code in ("255", "124"):
            with mock.patch.dict(os.environ, STUB_EXIT=code), self.assertRaisesRegex(rb.RunError, "exit " + code):
                self.runner().go(3)
            self.assertEqual(self.bus.state()["mode"], "off")

    def test_failed_cut_keeps_the_first_reason(self):
        self.start_guard()
        r = self.runner()
        r.test = lambda s: (setattr(self.spot, "deaf", True), self.boom())
        with self.assertRaisesRegex(rb.RunError, "first reason; THE CUT FAILED"):
            r.go(3)

    def boom(self):
        raise rb.RunError("first reason")

    def test_unexpected_error_is_exit_2(self):
        with mock.patch.object(rb, "load", side_effect=KeyError("x")), mock.patch("traceback.print_exc"):
            self.assertEqual(rb.main(["--board", "NS-01"]), 2)
        with mock.patch("sys.stderr"):
            self.assertEqual(rb.main(["--board", "NS-21"]), 2)

    def test_signal_ends_with_the_bus_off(self):
        p = self.start_script(STUB_S="20")
        self.until(lambda: "run --board" in self.calls(), 10)
        p.send_signal(signal.SIGTERM)
        self.assertIn("stopped by signal 15", p.communicate(timeout=15)[1])
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self.bus.state()["mode"], "off")

    def test_dry_run_with_the_real_app_leaves_the_bus_alone(self):
        shutil.rmtree(os.path.join(self.home, "repo"))
        os.symlink(os.path.dirname(BRINGUP), os.path.join(self.home, "repo"))
        open(os.path.join(self.home, "up"), "w").close()
        r = self.runner()
        r.sim = True
        self.assertTrue(r.go(30))
        self.assertIn("stage 5: PASS", " ".join(self.said))
        self.assertTrue(os.path.exists(os.path.join(self.run_cfg["results_dir"], "sim/NS-01/latest.json")))
        self.assertEqual(self.spot.sent, [])

    def test_config_values_are_checked(self):
        p = os.path.join(self.tmp.name, "c.json")
        for bad in ({"boards_ok": "NS-01"}, {"boards_ok": ["all"]}, {"boards_ok": ["NS-21"]}, {"dut_repo": "x; reboot"}, {"max_bus_ma": 0}):
            with open(p, "w") as f:
                json.dump(dict(self.cfg, settle_s=1, **bad), f)
            with self.assertRaisesRegex(rb.RunError, "bad value"):
                rb.load(p)


# Only this file's tests: the inherited ones run in test_spotter_bus.py
for _n in dir(base.TestBus):
    if _n.startswith("test_"):
        setattr(TestRunBoard, _n, None)


if __name__ == "__main__":
    unittest.main()
