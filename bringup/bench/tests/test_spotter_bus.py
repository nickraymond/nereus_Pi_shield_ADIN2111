"""spotter_bus.py against a simulated monitor + Spotter (files only, short timings)."""
import fcntl
import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import spotter_bus as sb  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mac_standin  # noqa: E402,F401

sb.POLL_S = 0.005
NODE = "0123456789abcdef"


class FakeSpotter(threading.Thread):
    """Consumes cmd.txt like the monitor and answers like the bridge: commit = bus blip, stub window, then schedule."""

    def __init__(self, d, stub=0.3):
        super().__init__(daemon=True)
        self.d, self.stub = d, stub
        os.makedirs(d)
        self.cmd = os.path.join(d, "cmd.txt")
        self.keys = {"bridgePowerControllerEnabled": 1, "sampleIntervalMs": 3600000, "sampleDurationMs": 600000}
        self.staged, self.sent = {}, []
        self.off_at, self.stop, self.deaf, self.refuse, self.stuck_on = None, False, False, None, False
        self.lose_commit = self.silent = False
        self.lose = lambda line: False  # lines the monitor takes from cmd.txt but the port does not
        open(self.cmd, "w").close()
        open(os.path.join(os.path.dirname(d), "events.log"), "a").close()
        self.log("boot")

    def log(self, s):
        if self.silent:
            return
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
                        if not self.lose(line):
                            self.handle(line)
                            with open(os.path.join(os.path.dirname(self.d), "events.log"), "a") as e:
                                e.write("2026-01-01T00:00:00Z [%s] >>> SENT: %s\n" % (os.path.basename(self.d), line))
            time.sleep(0.003)

    def handle(self, line):
        self.sent.append(line)
        w = line.split()
        if w[2] == "set" and w[6] != self.refuse:
            self.staged[w[6]] = int(w[7])
        elif w[2] == "get":
            self.log("Value: %d" % dict(self.keys, **self.staged).get(w[5], 0))
        elif w[2] == "commit" and not self.lose_commit:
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
        sb.ALLOWED.add("SPOT-TEST")
        self.cfg = dict(sb.DEFAULTS, spotter="SPOT-TEST", bridge=NODE, dut="pi@192.0.2.1", log_root=t,
                        state_dir=os.path.join(t, "state"), allow_send=True, min_free_mb=1, consume_s=0.3, set_s=0.03,
                        reply_s=0.3, on_s=1, cut_s=1.5, settle_s=0, settle_max_s=0.01, guard_tick_s=0.03, guard_stale_s=1,
                        retry_s=0.2)
        self.spot = FakeSpotter(os.path.join(t, "SPOT-TEST"))
        self.spot.start()
        self.said, self.halts, self.stop_guard = [], [], False
        self.dut_up, self.dut_uptime = False, 1
        self.bus = self.make()
        self.thread = None

    def make(self, stuck=False, **change):
        bus = sb.Bus(dict(self.cfg, **change), say=self.said.append)

        def halt(dut, booted_within=None):
            ok = self.dut_up and (booted_within is None or self.dut_uptime < booted_within)
            if ok:
                self.halts.append(dut)
            return ok
        bus.halt_dut, bus.dut_answers = halt, lambda: self.dut_up
        bus.lock_s = 0.5 if stuck else 10
        return bus

    def tearDown(self):
        self.stop_guard = self.spot.stop = True
        if self.thread:
            self.thread.join(5)
        self.spot.join(5)
        self.tmp.cleanup()

    def start_guard(self, bus=None, reload=None):
        self.guard = bus or self.make()
        self.thread = threading.Thread(target=self.guard.guard, args=(lambda: self.stop_guard, reload), daemon=True)
        self.thread.start()
        self.until(self.alive)

    def alive(self):
        try:
            self.bus.need_guard()
            return True
        except sb.BusError:
            return False

    def arm(self, seconds=60, **change):
        now = sb.boottime()
        st = dict({"mode": "armed", "boot": sb.boot_id(), "start": now, "deadline": now + seconds,
                   "target": {k: self.cfg[k] for k in sb.TARGET}}, **change)
        self.bus._save(self.bus.path, st)

    def until_off(self):
        self.until(lambda: self.bus.state()["mode"] == "off")
        self.assertEqual(self.spot.keys["bridgePowerControllerEnabled"], 1)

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
        self.bus.cfg["allow_send"] = False
        for call in (lambda: self.bus.on(1), self.bus.off, self.bus.restore):
            with self.assertRaisesRegex(sb.BusError, "allow_send"):
                call()
        self.assertEqual(self.spot.sent, [])

    def test_long_run_is_cut_by_the_guard(self):
        self.start_guard()
        self.bus.on(0.6 / 60)
        self.assertEqual(self.spot.keys["bridgePowerControllerEnabled"], 0)
        self.dut_up = True
        self.until_off()
        self.assertEqual(self.spot.keys["sampleIntervalMs"], 5400000)
        self.assertEqual(self.spot.keys["sampleDurationMs"], 120000)
        self.assertGreaterEqual(len(self.halts), 2)  # before the commit, and in the window after it
        self.assertIn("cutting the bus: the run passed its time limit", self.said)

    # QE round 1, finding 1
    def test_guard_started_before_permission_still_cuts(self):
        self.start_guard(self.make(allow_send=False))
        self.bus.on(0.6 / 60)
        self.until_off()

    def test_guard_started_with_a_broken_config_still_cuts(self):
        def broken():
            raise ValueError("bad json")
        short = {k: v for k, v in self.cfg.items() if k not in ("spotter", "bridge", "dut", "log_root")}
        g = self.make()
        g.cfg = dict(short, log_root="/nonexistent")
        self.arm(0)
        self.start_guard(g, broken)
        self.until_off()

    # finding 2
    def test_any_invalid_state_is_cut(self):
        good = {"mode": "armed", "boot": sb.boot_id(), "start": 5, "deadline": 60,
                "target": {k: self.cfg[k] for k in sb.TARGET}}
        bad = ["{", "null", "[]", "3", '{"mode": "armed"}', '{"mode": "sleepy"}', '{"mode": []}', "",
               json.dumps(dict(good, deadline=None)), json.dumps(dict(good, target=None)),
               json.dumps(dict(good, deadline=float("nan"))), json.dumps(dict(good, deadline=float("inf"))),
               json.dumps(dict(good, deadline=1e300)), json.dumps(dict(good, deadline=4))]
        for text in bad:
            with open(self.bus.path, "w") as f:
                f.write(text)
            self.assertEqual(self.bus.state()["mode"], "bad", text)
            self.assertTrue(self.bus.due(self.bus.state()))
        self.start_guard()
        self.until_off()

    def test_deleted_state_of_a_live_run_is_cut(self):
        self.arm()
        self.start_guard()
        self.until(lambda: self.guard.live)
        os.remove(self.bus.path)
        self.until_off()

    def test_full_disk_does_not_stop_the_cut_or_repeat_it(self):
        self.arm(0.2)
        g = self.make()

        def full(path, obj):
            raise OSError(28, "No space left on device")
        self.start_guard_unchecked(g, full)
        self.until(lambda: "bus off" in self.said)
        time.sleep(0.6)
        self.assertEqual(len([x for x in self.spot.sent if "commit" in x]), 1)

    def start_guard_unchecked(self, g, save):
        g._save = save
        self.thread = threading.Thread(target=g.guard, args=(lambda: self.stop_guard,), daemon=True)
        self.thread.start()

    def test_stuck_lock_does_not_stop_the_guard(self):
        self.arm(0)
        with open(os.path.join(self.cfg["state_dir"], "lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.bus.lock_s = 0.1
            with self.assertRaisesRegex(sb.BusError, "still busy"):
                self.bus.release()
            self.start_guard(self.make(stuck=True))
            self.until_off()

    def test_other_user_refused(self):
        real = os.geteuid
        os.geteuid = lambda: real() + 1
        try:
            with self.assertRaisesRegex(sb.BusError, "not with sudo"):
                self.make()
        finally:
            os.geteuid = real

    def test_low_disk_refused(self):
        self.start_guard()
        self.bus.cfg["min_free_mb"] = 1e12
        with self.assertRaisesRegex(sb.BusError, "MB free"):
            self.bus.on(1)

    def test_old_schedule_rejected_by_bridge_still_cuts(self):
        self.spot.refuse = "sampleIntervalMs"
        self.bus.off()
        self.assertEqual(self.bus.state()["mode"], "off")

    # finding 3
    def test_wake_halts_only_a_pi_that_booted_in_it(self):
        self.bus._save(self.bus.path, {"mode": "off"})
        self.dut_up, self.dut_uptime = True, 5000
        self.start_guard()
        time.sleep(0.15)
        self.spot.log("[BRIDGE_SYS] Bridge bus power: 1")
        time.sleep(0.3)
        self.assertEqual(self.halts, [])  # bench supply: up since long before the wake
        self.dut_uptime = 10
        self.until(lambda: self.halts)

    def test_release_ends_the_guards_interest(self):
        self.arm()
        with self.assertRaisesRegex(sb.BusError, "use off first"):
            self.bus.release()
        self.bus._save(self.bus.path, {"mode": "off"})
        self.bus.release()
        self.dut_up = True
        self.start_guard()
        self.spot.log("[BRIDGE_SYS] Bridge bus power: 1")
        time.sleep(0.2)
        self.assertEqual(self.halts, [])

    # findings 4-9
    def test_dut_answers(self):
        import socket
        real = socket.create_connection
        cases = ((ConnectionRefusedError(), True), (TimeoutError(), False), (OSError(113, "No route"), False))
        try:
            for err, want in cases:
                def fake(*a, **k):
                    raise err
                socket.create_connection = fake
                self.assertEqual(sb.Bus.dut_answers(self.bus), want)
        finally:
            socket.create_connection = real

    def test_config_is_checked(self):
        p = os.path.join(self.tmp.name, "c.json")
        ok = {"spotter": "SPOT-TEST", "bridge": NODE, "dut": "pi@192.0.2.1"}
        for change, msg in (({"allow_send": "false"}, "allow_send"), ({"cut_s": "9"}, "cut_s"), ({"cut_s": True}, "cut_s"),
                            ({"spotter": "SPOT-33361C"}, "ALLOWED"), ({"bridge": "1"}, "bridge"),
                            ({"dut": "pi@shieldhost.local"}, "IPv4")):
            with open(p, "w") as f:
                json.dump(dict(ok, **change), f)
            with self.assertRaisesRegex(sb.BusError, msg):
                sb.load_config(p)
        with open(p, "w") as f:
            json.dump(ok, f)
        self.assertIs(sb.load_config(p)["allow_send"], False)

    def test_restore_puts_the_first_schedule_back(self):
        before = dict(self.spot.keys)
        self.start_guard()
        self.bus.on(1)
        self.bus.off()
        self.bus.restore()
        self.until(lambda: self.spot.keys == before)
        self.assertEqual(self.bus.state()["mode"], "released")

    # QE round 2
    def test_restore_halts_the_pi_and_waits_for_off(self):
        self.bus._save(self.bus.original(), {sb.CONTROL: 1, sb.INTERVAL: 3600000, sb.DURATION: 600000})
        self.bus.dut_answers = lambda: False  # off before the commit, up in the window after it
        self.dut_up = True
        self.bus.restore()
        self.assertTrue(self.halts)
        self.assertEqual(self.bus._last_bus(), "0")

    def test_restore_keeps_the_copy_when_the_commit_is_lost(self):
        self.bus._save(self.bus.original(), {sb.CONTROL: 1, sb.INTERVAL: 3600000, sb.DURATION: 600000})
        self.spot.lose_commit = True
        with self.assertRaisesRegex(sb.BusError, "NOT CONFIRMED"):
            self.bus.restore()
        self.assertTrue(os.path.exists(self.bus.original()))

    def test_restore_of_always_on_must_be_asked_for(self):
        self.bus._save(self.bus.original(), {sb.CONTROL: 0, sb.INTERVAL: 3600000, sb.DURATION: 600000})
        with self.assertRaisesRegex(sb.BusError, "ALWAYS ON"):
            self.bus.restore()
        self.assertEqual(self.spot.sent, [])
        self.bus.restore(always_on=True)
        self.assertIn("THE BUS STAYS ON", self.said[-1])

    def test_off_before_the_first_on_keeps_the_earlier_schedule(self):
        before = dict(self.spot.keys)
        self.bus.off()
        with open(self.bus.original()) as f:
            self.assertEqual(json.load(f), before)

    def test_own_schedule_is_never_saved_as_the_original(self):
        self.spot.keys = {sb.CONTROL: 1, sb.INTERVAL: 5400000, sb.DURATION: 120000}
        self.bus.save_original(self.bus.console())
        self.assertFalse(os.path.exists(self.bus.original()))

    def test_unreadable_and_unwritable_state_is_cut_once(self):
        def broken(*a):
            raise OSError(5, "I/O error")
        g = self.make()
        g._raw = broken
        self.start_guard_unchecked(g, broken)
        self.until(lambda: "bus off" in self.said)
        time.sleep(0.6)
        self.assertEqual(len([x for x in self.spot.sent if "commit" in x]), 1)

    # QE round 3
    def test_remembered_cut_does_not_cover_a_later_run(self):
        def broken(*a):
            raise OSError(5, "I/O error")
        g = self.make()
        g.done = sb.UNREADABLE  # an earlier run, cut while the file could not be read
        self.arm()
        self.start_guard(g)
        self.until(lambda: g.live)
        g._raw = broken
        self.until(lambda: "bus off" in self.said)

    def test_last_bus_line_in_the_previous_days_log(self):
        self.spot.log("[BRIDGE_SYS] Bridge bus power: 1")
        with open(os.path.join(self.spot.d, "console_20260102.log"), "w") as f:
            f.write("nothing about the bus\n")
        self.assertEqual(self.bus._last_bus(), "1")

    def test_on_refused_during_a_scheduled_wake(self):
        self.bus._save(self.bus.path, {"mode": "off"})
        self.start_guard()
        self.spot.log("[BRIDGE_SYS] Bridge bus power: 1")
        with self.assertRaisesRegex(sb.BusError, "scheduled wake"):
            self.bus.on(1)

    def test_cut_waits_until_the_current_shows_the_pi_off(self):
        bus = self.make(settle_max_s=5)
        con = bus.console()
        mark, line = con.mark(), "1.0 " + NODE + ", power | tick: 1, rtc: x, addr: 65, voltage: 23.9, current: %.4f"
        self.spot.log(line % 0.051)
        self.spot.log((line % 0.010).replace(NODE, "another node"))
        t = threading.Timer(0.4, lambda: self.spot.log(line % 0.015))
        t.start()
        t0 = time.monotonic()
        bus._settle(con, mark)
        self.assertTrue(0.35 < time.monotonic() - t0 < 3)
        self.spot.log(line % 0.051)
        bus.cfg["settle_max_s"] = con.cfg["settle_max_s"] = 0.3
        bus._settle(con, mark)
        self.assertIn("still 51 mA", self.said[-1])

    def test_lock_time_is_above_the_longest_cut(self):
        c = sb.DEFAULTS
        longest = c["cut_s"] + c["settle_max_s"] + 2 * c["ssh_s"] + 10 * (c["consume_s"] + c["reply_s"]) + 3 * c["set_s"]
        self.assertGreater(sb.Bus(dict(c, state_dir=self.cfg["state_dir"])).lock_time(), longest)

    def test_extend_needs_the_guard(self):
        self.arm()
        with self.assertRaisesRegex(sb.BusError, "guard is not running"):
            self.bus.extend(1)

    def test_second_off_sends_nothing(self):
        self.bus.off()
        n = len(self.spot.sent)
        self.bus.off()
        self.assertEqual(len(self.spot.sent), n)

    # Seen on the real Spotter, 2026-12-22: status said NOT RUNNING right after an off
    def test_guard_beats_again_as_soon_as_an_off_is_done(self):
        self.start_guard(self.make(guard_tick_s=0.5))  # slower than the check below: only the beat after the cut counts
        self.bus.cfg["guard_stale_s"], self.spot.stub = 0.3, 1.2
        self.arm()
        off = threading.Thread(target=self.bus.off)
        off.start()
        self.until(lambda: self.bus.state()["mode"] == "cutting" and not self.alive())
        time.sleep(0.6)  # past the guard's last tick before the cut
        self.bus.status()
        self.assertIn("while a cut is under way", self.said[-3])
        off.join(5)
        time.sleep(0.1)
        self.assertTrue(self.alive())

    # Seen on the real Spotter, 2026-12-23: it printed nothing, but took a `reset`
    def test_silent_console_still_gets_the_cut_once(self):
        self.cfg["cut_s"] = 0.5
        self.dut_up = True
        self.start_guard()
        self.spot.keys[sb.CONTROL] = 0
        self.spot.silent = True
        self.arm(0)
        self.until(lambda: self.spot.keys[sb.CONTROL] == 1)
        self.until(lambda: any("sent 0 min ago" in x for x in self.said))
        n = len(self.halts)
        self.assertGreaterEqual(n, 2)  # before the cut, and again when the commit booted the Pi
        self.until(lambda: len(self.halts) > n + 1)  # and while waiting: a wake may have booted it
        self.assertEqual(self.commits(), 1)
        self.bus.status()
        self.assertIn("NOT CONFIRMED", self.said[-2])
        with self.assertRaisesRegex(sb.BusError, "NOT CONFIRMED"):
            self.bus.off()
        self.spot.silent = False
        with open(os.path.join(self.spot.d, "console_20260101.log"), "a") as f:
            f.write("Bridge bus power: 0\nhandle_power_states, power off for: 3152000\n")
        self.until(lambda: self.bus.state()["mode"] == "off")
        self.assertEqual(self.commits(), 1)

    def commits(self):
        return len([x for x in self.spot.sent if "commit" in x])

    def silent_run(self, **cfg):
        self.cfg.update(cut_s=0.5, **cfg)
        self.spot.keys[sb.CONTROL] = 0
        self.spot.silent = True

    # QE PR 48 round 1, finding 1: the monitor empties cmd.txt before it writes to the port
    def test_blind_cut_lost_on_the_way_is_tried_again_soon(self):
        for lose in (lambda x: True, lambda x: x.endswith("%s 1" % sb.CONTROL), lambda x: "commit" in x):
            self.silent_run()
            self.spot.sent.clear()
            self.said.clear()
            self.spot.lose = lose
            self.arm(0)
            if not self.thread:
                self.start_guard()
            self.until(lambda: any("did not report" in x for x in self.said))
            self.assertEqual(self.commits(), 0)
            self.assertNotIn("blind", self.bus.state())
            self.spot.lose = lambda x: False
            self.until(lambda: self.commits() == 1 and self.spot.keys[sb.CONTROL] == 1)
            self.spot.silent = False
            self.spot.log("power | tick")
            self.until_off()

    # finding 2
    def test_lone_power_0_does_not_end_a_blind_cut(self):
        self.silent_run()
        self.start_guard()
        self.arm(0)
        self.until(lambda: self.bus.state().get("blind"))
        self.spot.keys[sb.CONTROL], self.spot.off_at = 0, None  # as if the bridge never took it
        self.spot.silent = False
        self.spot.log("[BRIDGE_SYS] Bridge bus power: 0")
        self.until(lambda: self.commits() == 2)
        self.until_off()

    # finding 4
    def test_blind_cut_is_not_repeated_when_the_state_cannot_be_saved(self):
        self.silent_run()
        self.arm(0)
        g = self.make()

        def full(path, obj):
            raise OSError(28, "No space left on device")
        self.start_guard_unchecked(g, full)
        self.until(lambda: len([x for x in self.said if "sent 0 min ago" in x]) >= 3)
        self.assertEqual(self.commits(), 1)

    def test_blind_cut_that_failed_is_sent_again_when_the_console_is_back(self):
        self.cfg["cut_s"] = 0.5
        self.start_guard()
        self.spot.keys[sb.CONTROL] = 0
        self.spot.silent = self.spot.lose_commit = True
        self.arm(0)
        self.until(lambda: any("sent 0 min ago" in x for x in self.said))
        self.spot.silent = self.spot.lose_commit = False
        self.spot.log("power | tick")
        self.until_off()

    def test_blind_cut_is_repeated_after_blind_s(self):
        self.cfg.update(cut_s=0.5, blind_s=1)
        self.start_guard()
        self.spot.silent = True
        self.arm(0)
        self.until(lambda: self.commits() == 2, 8)

    def test_status_without_a_guard(self):
        self.bus.status()
        self.assertEqual(self.said[0], "guard: NOT RUNNING")

    # QE on c3ce0fb
    def test_unfinished_cut_does_not_hide_a_dead_guard(self):
        now = sb.boottime()
        self.arm(mode="cutting")
        for beat in (None, {"boot": sb.boot_id(), "t": now - self.bus.lock_time() - 1}, {"boot": "earlier", "t": now}):
            if beat:
                self.bus._save(self.bus.beat, beat)
            self.said.clear()
            self.bus.status()
            self.assertEqual(self.said[0], "guard: NOT RUNNING", beat)

    def test_early_zero_after_commit_is_not_off(self):
        t0 = time.monotonic()
        self.bus.off()
        self.assertGreaterEqual(time.monotonic() - t0, self.spot.stub)

    def test_extend_moves_the_deadline_and_is_capped(self):
        self.start_guard()
        self.arm()
        self.bus.extend(30)
        self.assertGreater(self.bus.state()["deadline"] - sb.boottime(), 29 * 60)
        with self.assertRaisesRegex(sb.BusError, "in total"):
            self.bus.extend(120)

    def test_restart_of_this_pi_cuts(self):
        self.arm(600, boot="another boot")
        self.start_guard()
        self.until_off()

    def test_failed_on_stays_armed(self):
        self.start_guard()
        self.spot.refuse = "bridgePowerControllerEnabled"
        with self.assertRaisesRegex(sb.BusError, "reads back"):
            self.bus.on(1)
        self.assertEqual(self.bus.state()["mode"], "armed")

    def test_monitor_down_leaves_no_pending_command_then_retries(self):
        self.spot.deaf = True
        with self.assertRaisesRegex(sb.BusError, "did not pick up"):
            self.bus.off()
        self.assertEqual(os.path.getsize(self.spot.cmd), 0)
        self.assertEqual(self.bus.state()["mode"], "cutting")
        self.start_guard()
        self.spot.deaf = False
        self.until_off()

    def test_bus_that_stays_on_is_an_error(self):
        self.spot.stuck_on = True
        with self.assertRaisesRegex(sb.BusError, "NOT CONFIRMED OFF"):
            self.bus.off()
        self.assertEqual(self.bus.state()["mode"], "cutting")

    def test_log_day_change(self):
        con = self.bus.console()
        mark = con.mark()
        self.spot.log("a")
        with open(os.path.join(self.spot.d, "console_20260102.log"), "w") as f:
            f.write("b\nhalf")
        self.assertEqual([x.split()[-1] for x in con.since(mark)], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
