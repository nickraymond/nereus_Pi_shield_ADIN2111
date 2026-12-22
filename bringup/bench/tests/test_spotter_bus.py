"""spotter_bus.py against a simulated monitor + Spotter (files only, short timings)."""
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import spotter_bus as sb  # noqa: E402

NODE = "0123456789abcdef"


class FakeSpotter(threading.Thread):
    """Consumes cmd.txt like the monitor and answers like the bridge: commit = bus blip, stub window, then schedule."""

    def __init__(self, d, stub=0.6):
        super().__init__(daemon=True)
        self.d, self.stub = d, stub
        os.makedirs(d)
        self.cmd = os.path.join(d, "cmd.txt")
        self.keys = {"bridgePowerControllerEnabled": 1}
        self.staged, self.sent = {}, []
        self.off_at, self.stop, self.deaf, self.ignore_set, self.stuck_on = None, False, False, False, False
        open(self.cmd, "w").close()
        self.log("boot")

    def log(self, s):
        with open(os.path.join(self.d, "console_20260101.log"), "a") as f:
            f.write("2026-01-01T00:00:00Z %s\n" % s)

    def run(self):
        while not self.stop:
            if self.off_at and time.monotonic() > self.off_at and not self.stuck_on:
                self.off_at = None
                self.log("[BRIDGE_SYS] Bridge bus power: 0")
                self.log("[BRIDGE] handle_power_states, power off for: 3152000")
            if not self.deaf:
                with open(self.cmd, "r+") as f:
                    line = f.read().strip()
                    if line:
                        f.truncate(0)
                        self.handle(line)
            time.sleep(0.01)

    def handle(self, line):
        self.sent.append(line)
        w = line.split()
        if w[2] == "set" and not self.ignore_set:
            self.staged[w[6]] = int(w[7])
        elif w[2] == "get":
            self.log("Value: %d" % dict(self.keys, **self.staged).get(w[5], 0))
        elif w[2] == "commit":
            self.keys.update(self.staged)
            self.log("[BRIDGE_SYS] Bridge bus power: 0")
            self.log("[BRIDGE_SYS] Bridge bus power: 1")
            if self.keys["bridgePowerControllerEnabled"]:
                self.log("[BRIDGE] handle_power_states, power on for: 120000")
                self.off_at = time.monotonic() + self.stub
            else:
                self.off_at = None
                self.log("[BRIDGE] handle_power_states, power on for: 4294967295")


class TestBus(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.cfg = dict(sb.DEFAULTS, spotter="SPOT-TEST", bridge=NODE, dut="pi@x", log_root=t,
                        state_dir=os.path.join(t, "state"), allow_send=True, consume_s=0.5, reply_s=0.3, on_s=1,
                        cut_s=2, settle_s=0, guard_tick_s=0.05, guard_stale_s=1, retry_s=0.2)
        self.spot = FakeSpotter(os.path.join(t, "SPOT-TEST"))
        self.spot.start()
        self.said, self.halts, self.stop_guard = [], [], False
        self.dut_up = False
        self.bus = self.make()
        self.thread = None

    def make(self):
        bus = sb.Bus(self.cfg, say=self.said.append)

        def dut(command):
            if "poweroff" in command and self.dut_up:
                self.halts.append(command)
            return self.dut_up
        bus.dut = dut
        return bus

    def tearDown(self):
        self.stop_guard = self.spot.stop = True
        if self.thread:
            self.thread.join(5)
        self.spot.join(5)
        self.tmp.cleanup()

    def start_guard(self):
        self.thread = threading.Thread(target=self.make().guard, args=(lambda: self.stop_guard,), daemon=True)
        self.thread.start()
        self.until(self.bus.guard_alive)

    def until(self, test, timeout=5):
        end = time.monotonic() + timeout
        while not test():
            self.assertLess(time.monotonic(), end, "timed out; said %s" % self.said)
            time.sleep(0.02)

    def test_on_refused_without_guard(self):
        with self.assertRaisesRegex(sb.BusError, "guard is not running"):
            self.bus.on(1)
        self.assertEqual(self.spot.sent, [])

    def test_on_refused_when_dut_is_up(self):
        self.start_guard()
        self.dut_up = True
        with self.assertRaisesRegex(sb.BusError, "is up"):
            self.bus.on(1)
        self.assertEqual(self.spot.sent, [])

    def test_nothing_sent_without_permission(self):
        self.start_guard()
        self.cfg["allow_send"] = False
        with self.assertRaisesRegex(sb.BusError, "allow_send"):
            self.bus.on(1)
        with self.assertRaisesRegex(sb.BusError, "allow_send"):
            self.bus.cut("test")
        self.assertEqual(self.spot.sent, [])

    def test_long_run_is_cut_by_the_guard(self):
        self.start_guard()
        self.bus.on(1.0 / 60)
        self.assertEqual(self.spot.keys["bridgePowerControllerEnabled"], 0)
        self.dut_up = True
        self.until(lambda: self.bus.state()["mode"] == "off")
        self.assertEqual(self.spot.keys, {"bridgePowerControllerEnabled": 1, "sampleIntervalMs": 5400000,
                                          "sampleDurationMs": 120000})
        self.assertGreaterEqual(len(self.halts), 2)  # before the commit, and in the window after it
        self.assertIn("cutting the bus: the run passed its time limit", self.said)

    def test_early_zero_after_commit_is_not_off(self):
        t0 = time.monotonic()
        self.bus.cut("test")
        self.assertGreaterEqual(time.monotonic() - t0, self.spot.stub)

    def test_extend_moves_the_deadline_and_is_capped(self):
        self.start_guard()
        self.bus.on(1)
        self.bus.extend(30)
        self.assertGreater(self.bus.state()["deadline"] - sb.boottime(), 29 * 60)
        with self.assertRaisesRegex(sb.BusError, "in total"):
            self.bus.extend(120)

    def test_restart_of_this_pi_cuts(self):
        self.bus._write(self.bus.path, {"mode": "armed", "boot": "another boot", "start": 0, "deadline": 1e12})
        self.start_guard()
        self.until(lambda: self.bus.state()["mode"] == "off")

    def test_unreadable_state_cuts(self):
        with open(self.bus.path, "w") as f:
            f.write("{")
        self.start_guard()
        self.until(lambda: self.bus.state()["mode"] == "off")

    def test_failed_on_stays_armed(self):
        self.start_guard()
        self.spot.ignore_set = True
        with self.assertRaisesRegex(sb.BusError, "reads back"):
            self.bus.on(1)
        self.assertEqual(self.bus.state()["mode"], "armed")

    def test_monitor_down_leaves_no_pending_command_then_retries(self):
        self.spot.deaf = True
        with self.assertRaisesRegex(sb.BusError, "did not pick up"):
            self.bus.cut("test")
        self.assertEqual(os.path.getsize(self.spot.cmd), 0)
        self.assertEqual(self.bus.state()["mode"], "cutting")
        self.start_guard()
        self.spot.deaf = False
        self.until(lambda: self.bus.state()["mode"] == "off")

    def test_bus_that_stays_on_is_an_error(self):
        self.spot.stuck_on = True
        with self.assertRaisesRegex(sb.BusError, "NOT CONFIRMED OFF"):
            self.bus.cut("test")
        self.assertEqual(self.bus.state()["mode"], "cutting")

    def test_scheduled_wake_halts_the_pi_but_bench_power_does_not(self):
        self.bus._write(self.bus.path, {"mode": "off"})
        self.dut_up = True
        self.start_guard()
        time.sleep(0.4)
        self.assertEqual(self.halts, [])
        self.spot.log("[BRIDGE_SYS] Bridge bus power: 1")
        self.until(lambda: self.halts)

    def test_log_day_change(self):
        mark = self.bus.con.mark()
        self.spot.log("a")
        with open(os.path.join(self.spot.d, "console_20260102.log"), "w") as f:
            f.write("b\nhalf")
        self.assertEqual([x.split()[-1] for x in self.bus.con.since(mark)], ["a", "b"])

    def test_field_spotter_refused(self):
        p = os.path.join(self.tmp.name, "c.json")
        with open(p, "w") as f:
            f.write('{"spotter": "SPOT-33361C", "bridge": "%s", "dut": "pi@x"}' % NODE)
        with self.assertRaisesRegex(sb.BusError, "field unit"):
            sb.load_config(p)


if __name__ == "__main__":
    unittest.main()
