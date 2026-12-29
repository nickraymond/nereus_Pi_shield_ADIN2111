"""Unit tests for shieldtest on the simulated board. Run from bringup/: python3 -m unittest discover tests"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from shieldtest import cli, pins, report, runner, stages  # noqa: E402
from shieldtest.hw import adin as A  # noqa: E402
from shieldtest.hw import bme280  # noqa: E402
from shieldtest.hw import make_hw  # noqa: E402
from shieldtest.hw.crc8 import crc8  # noqa: E402
from shieldtest.hw.sim import SimBoard  # noqa: E402
from shieldtest.stages import s0_probe  # noqa: E402
from shieldtest.runner import ManualStore, load_json, parse_number  # noqa: E402

OPTS = {"sim": True, "peer": "pi@nsref", "setup": "a", "no_tty": True}


def run(stage_ids, board=None, opts=None, fault=(), data=None, answers=None, prep=None):
    b = board or SimBoard()
    b.fault |= set(fault)
    hw = make_hw(sim=True, sim_board=b)
    data = data or tempfile.mkdtemp(prefix="shieldtest_")
    store = ManualStore(os.path.join(data, "NS-01"))
    for k, v in cli.sim_probe_values().items():
        store.put(k, v)
    if prep:
        prep(store, b)
    base = cli.sim_answer_fn(hw)

    def answer(key, prompt, kind):
        if answers and key in answers:
            return answers[key]
        return base(key, prompt, kind)

    o = dict(OPTS, **(opts or {}))
    sel = [stages.BY_ID[str(i)] for i in stage_ids]
    lines = []
    status, res = runner.run_board("NS-01", sel, hw, o, data_root=data, answer_fn=answer, out=lines.append)
    return status, res, b, data, lines


class TestCrcAndFrames(unittest.TestCase):
    def test_crc8_check_value(self):
        self.assertEqual(crc8(b"123456789"), 0xF4)  # CRC-8 poly 0x07, init 0 (Linux crc8 msb, adin1110.c)

    def test_read_frame_matches_driver(self):
        sent = []

        class Spy:
            def xfer(self, d):
                sent.append(list(d))
                payload = list(A.PHY_ID_ADIN2111.to_bytes(4, "big"))
                return [0] * 4 + payload + [crc8(payload)]

        self.assertEqual(A.Adin(Spy()).read(A.REG_PHY_ID), A.PHY_ID_ADIN2111)
        hdr = [0x80, 0x01]
        self.assertEqual(sent[0][:4], hdr + [crc8(hdr), 0x00])  # CD|addr, addr, CRC, turnaround
        self.assertEqual(len(sent[0]), 9)

    def test_write_frame_matches_driver(self):
        sent = []

        class Spy:
            def xfer(self, d):
                sent.append(list(d))
                return [0] * len(d)

        A.Adin(Spy()).write(0x0D, 0x12345678)
        hdr = [0x80 | 0x20, 0x0D]
        data = [0x12, 0x34, 0x56, 0x78]
        self.assertEqual(sent[0], hdr + [crc8(hdr)] + data + [crc8(data)])

    def test_crc_error_detected(self):
        class Bad:
            def xfer(self, d):
                return [0] * 4 + [1, 2, 3, 4, 0x00]

        dev = A.Adin(Bad())
        with self.assertRaises(A.CrcError):
            dev.read(A.REG_PHY_ID)
        self.assertEqual(dev.crc_errors, 1)


class TestParse(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(parse_number("12k"), 12000)
        self.assertEqual(parse_number("4.7 kOhm"), 4700)
        self.assertEqual(parse_number("1M"), 1e6)
        self.assertEqual(parse_number("0.3"), 0.3)
        self.assertEqual(parse_number("3.31 V"), 3.31)
        self.assertEqual(parse_number("OL"), float("inf"))
        self.assertEqual(parse_number("open"), float("inf"))
        with self.assertRaises(ValueError):
            parse_number("45mA")

    def test_probe_rules(self):
        pts = {p["id"]: p for p in load_json("probe_points.json")["points"]}
        self.assertFalse(s0_probe.evaluate(pts["Q4"], "0.5")[0])   # 3V3 pulled down: a short
        self.assertTrue(s0_probe.evaluate(pts["Q4"], "3.31")[0])
        self.assertFalse(s0_probe.evaluate(pts["Q14"], "5.1")[0])  # J1 bridge: 5 V on PI_3V3 without the Pi
        self.assertFalse(s0_probe.evaluate(pts["Q14"], "3.3")[0])  # J1 bridge to the shield 3V3
        self.assertTrue(s0_probe.evaluate(pts["Q14"], "0.0")[0])
        self.assertFalse(s0_probe.evaluate(pts["Q2"], "60")[0])    # first-power current too high
        self.assertFalse(s0_probe.evaluate(pts["Q6"], "5.30")[0])
        self.assertTrue(s0_probe.evaluate(pts["Q6"], "5.11")[0])


class TestStagesSim(unittest.TestCase):
    def test_full_run_passes(self):
        status, res, _, _, _ = run(range(0, 9), opts={"detailed": True, "overload": True, "uart_loopback": True})
        self.assertEqual(status, runner.PASS, json.dumps(res["stages"], indent=1))
        self.assertEqual(res["stages"]["1"]["status"], "PASS")

    def test_wrong_adin_id_fails_and_stops(self):
        status, res, _, _, _ = run([1, 2], fault=["adin_id"])
        self.assertEqual(status, runner.FAIL)
        self.assertIn("S1_phy_id_1mhz", res["stages"]["1"]["failed"])
        self.assertNotIn("2", res["stages"])  # gated: stage 2 never ran

    def test_continue_runs_on(self):
        _, res, _, _, _ = run([1, 2], fault=["adin_id"], opts={"continue": True})
        self.assertIn("2", res["stages"])

    def test_crc_errors_at_25mhz(self):
        _, res, _, _, _ = run([1], fault=["crc"])
        self.assertIn("S1_crc_errors", res["stages"]["1"]["failed"])

    def test_generic_phy_fails(self):
        b = SimBoard()
        hw = make_hw(sim=True, sim_board=b)
        hw.sh.phy_driver = "Generic PHY"
        lines = []
        status, res = runner.run_board("NS-01", [stages.BY_ID["1"]], hw, dict(OPTS),
                                       data_root=tempfile.mkdtemp(), answer_fn=cli.sim_answer_fn(hw),
                                       out=lines.append)
        self.assertIn("S1_phy_driver_p0", res["stages"]["1"]["failed"])

    def test_generic_phy_at_boot_is_not_hidden_by_the_rebind(self):
        """Board 0037, 2026-12-29: Generic PHY at boot, ADIN1100 after stage 1 rebound the chip."""
        hw = make_hw(sim=True, sim_board=SimBoard())
        hw.sh.phy_driver_boot = "Generic PHY"
        _, res = runner.run_board("NS-01", [stages.BY_ID["1"]], hw, dict(OPTS), data_root=tempfile.mkdtemp(),
                                  answer_fn=cli.sim_answer_fn(hw), out=lambda s: None)
        self.assertEqual(sorted(res["stages"]["1"]["failed"]), ["S1_phy_driver_before_p0", "S1_phy_driver_before_p1"])

    def test_missing_ina(self):
        _, res, _, _, _ = run([2], fault=["ina_missing"])
        self.assertIn("S2_i2c0_devices", res["stages"]["2"]["failed"])

    def test_i2c3_stuck(self):
        _, res, _, _, _ = run([2], fault=["i2c3_stuck"])
        self.assertIn("S2_i2c3_sda_high", res["stages"]["2"]["failed"])

    def test_motor_open(self):
        _, res, _, _, _ = run([4], fault=["motor_open"])
        self.assertIn("S4_visen_fwd_v", res["stages"]["4"]["failed"])

    def test_payload_dead(self):
        _, res, _, _, _ = run([5], fault=["payload_dead"])
        self.assertIn("S5_on_delta_ma", res["stages"]["5"]["failed"])

    def test_overcurrent_aborts_and_goes_safe(self):
        status, res, b, _, _ = run([5], fault=["overcurrent"])
        self.assertEqual(status, runner.ABORT)
        self.assertEqual(b.gpio[26], 0)  # PAYLOAD_EN low after the abort
        self.assertEqual(b.gpio[5], 0)   # motor asleep

    def test_abort_stops_even_with_continue(self):  # QE S12 #3
        status, res, _, _, _ = run([5, 6], fault=["overcurrent"], opts={"continue": True})
        self.assertEqual(status, runner.ABORT)
        self.assertNotIn("6", res["stages"])

    def test_stage2_abort_in_reset_gives_chip_back(self):  # QE S12 #6
        class Board(SimBoard):
            def input_current(self):
                held = self.gpio.get(24, 1) == 0 and self.driver == "spidev"
                return SimBoard.input_current(self) + (0.5 if held else 0.0)
        status, res, b, _, _ = run([2], board=Board())
        self.assertEqual(status, runner.ABORT, res["stages"])
        self.assertEqual(b.driver, "adin1110")
        self.assertEqual(b.gpio[24], 1)

    def test_only_skipped_reports_skip(self):  # QE S12 #13
        status, res, _, _, _ = run([9, 10])
        self.assertEqual(status, runner.SKIP)

    def test_stage8_q3_with_unit(self):  # QE S12 #7
        status, res, _, _, _ = run([8], prep=lambda store, b: store.put("Q3", "24.0 V"))
        self.assertEqual(res["stages"]["8a"]["status"], runner.PASS, res["stages"]["8a"])
        self.assertIn("S8a_vbus_drop_v", res["metrics"])

    def test_sim_readings_refused_in_real_run(self):  # QE S12 #2
        d = tempfile.mkdtemp()
        ManualStore(d, sim=True).put("P2", "12k")
        self.assertEqual(ManualStore(d, sim=True).get("P2"), "12k")
        self.assertIsNone(ManualStore(d).get("P2"))
        ManualStore(d).put("P2", "0.4")
        self.assertEqual(ManualStore(d).get("P2"), "0.4")

    def test_real_stage0_refuses_sim_readings(self):  # QE S12 R2-1
        d = tempfile.mkdtemp()
        sim_store = ManualStore(os.path.join(d, "NS-01"), sim=True)
        for k, v in cli.sim_probe_values().items():
            sim_store.put(k, v)
        hw = make_hw(sim=True, sim_board=SimBoard())
        status, res = runner.run_board("NS-01", [stages.BY_ID["0"]], hw, dict(OPTS, sim=False),
                                       data_root=d, answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        self.assertEqual(status, runner.NEEDS_INPUT, res["stages"])

    def test_sim_write_never_overwrites_real_reading(self):  # QE S12 R2-1
        d = tempfile.mkdtemp()
        ManualStore(d).put("P2", "0.4")
        with self.assertRaises(RuntimeError):
            ManualStore(d, sim=True).put("P2", "12k")
        self.assertEqual(ManualStore(d).get("P2"), "0.4")

    def test_probe_short_fails_stage0(self):
        _, res, _, _, _ = run([0, 1], prep=lambda store, b: store.put("Q4", "0.4"))
        self.assertIn("Q4", res["stages"]["0"]["failed"])
        self.assertNotIn("1", res["stages"])

    def test_probe_missing_needs_input(self):
        def prep(store, b):
            d = store.load()
            d.pop("Q4")
            with open(store.path, "w") as f:
                json.dump(d, f)
        status, res, _, _, _ = run([0], prep=prep)
        self.assertEqual(status, runner.NEEDS_INPUT)
        self.assertIn("Q4", res["stages"]["0"]["note"])

    def test_peer_down(self):
        _, res, _, _, _ = run([7], fault=["fault_peer_down"])
        self.assertIn("S7a_peer_reachable", res["stages"]["7a"]["failed"])

    def test_slow_link_fails(self):
        b = SimBoard()
        hw = make_hw(sim=True, sim_board=b)
        hw.sh.iperf_mbps = 4.0
        status, res = runner.run_board("NS-01", [stages.BY_ID["7"]], hw, dict(OPTS),
                                       data_root=tempfile.mkdtemp(), answer_fn=cli.sim_answer_fn(hw),
                                       out=lambda *_: None)
        self.assertIn("S7a_tcp_tx_mbps", res["stages"]["7a"]["failed"])

    def test_bme280_compensation(self):
        # BMP280 datasheet 3.12 worked example (same T and P formulas as the BME280): 25.08 C, 100653.27 Pa
        cal = dict(T1=27504, T2=26435, T3=-1000, P1=36477, P2=-10685, P3=3024, P4=2855, P5=140, P6=-7,
                   P7=15500, P8=-14600, P9=6000, H1=0, H2=0, H3=0, H4=0, H5=0, H6=0)
        t, p, _ = bme280.compensate(cal, 519888, 415148, None)
        self.assertAlmostEqual(t, 25.08, places=2)
        self.assertAlmostEqual(p, 100653.27, places=1)

    def test_qwiic_bme280(self):
        _, res, _, _, _ = run([2])
        self.assertEqual(res["stages"]["2"]["status"], runner.PASS)
        _, res, _, _, _ = run([2], fault=["bme_missing"])
        self.assertIn("S2_bme280_found", res["stages"]["2"]["failed"])
        _, res, _, _, _ = run([2], fault=["bme_missing"], opts={"no_qwiic": True})
        self.assertEqual(res["stages"]["2"]["status"], runner.PASS)
        _, res, _, _, _ = run([2], opts={"detailed": True}, answers={"S2_room_t_c": "20.0"})
        self.assertIn("S2_bme280_t_delta_c", res["stages"]["2"]["failed"])

    def test_stage6_both_ports(self):
        _, res, b, _, _ = run([6], opts={"setup": "b"})
        self.assertEqual(res["stages"]["6b"]["status"], runner.PASS)
        self.assertLess(res["metrics"]["S6b_current_ma"], 1.0)  # fed at J10: the J9 shunt sees ~0
        # J10 = port 1 = p0 = eth0 dark: setup b fails, setup a passes, and latest.json keeps both
        hw = make_hw(sim=True)
        hw.sh.carrier["eth0"] = "0"
        data = tempfile.mkdtemp()
        for setup in ("b", "a"):
            runner.run_board("NS-01", [stages.BY_ID["6"]], hw, dict(OPTS, setup=setup), data_root=data,
                             answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        with open(os.path.join(data, "NS-01", "latest.json")) as f:
            st = json.load(f)["stages"]
        self.assertEqual(st["6b"]["status"], runner.FAIL)
        self.assertIn("S6b_link_s", st["6b"]["failed"])
        self.assertEqual(st["6a"]["status"], runner.PASS)
        self.assertNotIn("6", st)

    def test_setups_reported_apart(self):
        # 7a FAIL then 7b PASS: the summary shows both, and 8a / 8b stay blank (never run)
        data = tempfile.mkdtemp()
        b = SimBoard()
        hw = make_hw(sim=True, sim_board=b)
        for setup, mbps in (("a", 4.0), ("b", 8.9)):
            hw.sh.iperf_mbps = mbps
            runner.run_board("NS-01", [stages.BY_ID["7"]], hw, dict(OPTS, setup=setup), data_root=data,
                             answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        csv_p, _ = report.write(data, data)
        with open(csv_p) as f:
            row = list(__import__("csv").DictReader(f))[0]
        self.assertEqual((row["stage_7a"], row["stage_7b"], row["stage_8a"]), ("FAIL", "PASS", ""))

    def test_port_led(self):
        _, res, _, _, _ = run([7])
        self.assertEqual(res["stages"]["7a"]["status"], runner.PASS)
        self.assertEqual(res["metrics"]["S7a_digio_pinmux"], "0x00F0 -> 0x00F0")  # net.up set it already
        self.assertEqual(res["metrics"]["S7a_led_cntrl"], "0x8080 -> 0x8080")
        _, res, _, _, _ = run([7], answers={"S7a_led_blinked": "no"})
        self.assertIn("S7a_led_blinked", res["stages"]["7a"]["failed"])
        _, res, _, _, _ = run([7], fault=["led_stuck"])  # writes ignored: read-back never matches
        self.assertEqual(res["stages"]["7a"]["failed"], ["S7a_led1_setup"])
        _, res, _, _, _ = run([7], fault=["mii_error"])  # ioctl error: LED check fails, traffic still runs
        self.assertEqual(res["stages"]["7a"]["failed"], ["S7a_led1_setup"])
        self.assertIn("S7a_tcp_tx_mbps", res["metrics"])
        _, res, b, _, lines = run([7], opts={"no_led": True}, fault=["mii_error"])
        self.assertEqual(res["stages"]["7a"]["status"], runner.PASS)
        self.assertFalse(any("led" in l for l in lines))

    def test_port_led_on_by_default(self):
        hw = make_hw(sim=True, sim_board=SimBoard())
        for sid, phy in (("6", 2), ("7", 1)):
            runner.run_board("NS-01", [stages.BY_ID[sid]], hw, dict(OPTS, no_led=True), data_root=tempfile.mkdtemp(),
                             answer_fn=cli.sim_answer_fn(hw), out=lambda s: None)
            self.assertEqual(hw.mii.mmd[(phy, 0x1E, 0x8C82)], 0x8080, sid)  # enabled, link + activity
            self.assertEqual(hw.mii.mmd[(phy, 0x1E, 0x8C56)] & 0x0E, 0, sid)  # LED_1 routed to the pin
        for fault in ("led_stuck", "mii_error"):  # said on screen, never a failed check
            _, res, _, _, lines = run([6], fault=[fault])
            self.assertEqual(res["stages"]["6a"]["status"], runner.PASS, fault)
            self.assertTrue(any("port LED not set" in l for l in lines), fault)

    def test_led_first_read_must_agree(self):
        from shieldtest.hw import mii as M
        from shieldtest.hw.sim import SimMii
        m = SimMii(SimBoard())
        real, n = m.read, [0]

        def flaky(ifname, phy, reg):  # the very first read returns a stray value
            n[0] += 1
            return 0x0001 if n[0] == 1 else real(ifname, phy, reg)
        m.read = flaky
        regs = M.led1_on(m, "eth0")
        self.assertEqual(regs["DIGIO_PINMUX"], (0xFE, 0xF0))

    def test_skip_unknown_id(self):
        with self.assertRaises(SystemExit):
            cli.main(["--data", tempfile.mkdtemp(), "run", "--board", "NS-01", "--sim", "--auto-answer",
                      "--skip", "6a"])

    def test_fitted_runs_unattended(self):
        b = SimBoard()
        b.j8_plug = True  # loads and plug left on the board
        asked = []

        def no_person(key, prompt, kind):
            asked.append(key)
            raise AssertionError("asked %s with --fitted" % key)
        hw = make_hw(sim=True, sim_board=b)
        data = tempfile.mkdtemp()
        store = ManualStore(os.path.join(data, "NS-01"))
        for k, v in cli.sim_probe_values().items():
            store.put(k, v)
        status, res = runner.run_board("NS-01", [stages.BY_ID[i] for i in "345"], hw, dict(OPTS, fitted=True),
                                       data_root=data, answer_fn=no_person, out=lambda *_: None)
        self.assertEqual(status, runner.PASS, res["stages"])
        self.assertEqual(asked, [])
        for k in ("S3_ain1_open_v", "S3_j8_plug_removed"):
            self.assertEqual(res["metrics"][k], "not tested")
        self.assertEqual(res["metrics"]["S4_load_fitted"], "fitted")
        self.assertIn("not tested: S3_ain1_open_v, S3_j8_plug_removed", res["stages"]["3"]["note"])

    def test_fitted_never_hides_a_fail(self):
        # AIN1 stuck high: attended stage 3 FAILs; a later --fitted run can't clear it or count as golden
        b = SimBoard()
        b.j8_plug = True
        hw = make_hw(sim=True, sim_board=b)
        data = tempfile.mkdtemp()
        store = ManualStore(os.path.join(data, "NS-01"))
        for k, v in cli.sim_probe_values().items():
            store.put(k, v)
        answers = cli.sim_answer_fn(hw)

        def stuck(key, prompt, kind):
            r = answers(key, prompt, kind)
            b.j8_plug = True  # the wiper never leaves 3V3
            return r
        sel = [stages.BY_ID[str(i)] for i in range(6)]
        runner.run_board("NS-01", sel, hw, dict(OPTS, **{"continue": True}), data_root=data, answer_fn=stuck,
                         out=lambda *_: None)
        status, res = runner.run_board("NS-01", sel, hw, dict(OPTS, fitted=True), data_root=data,
                                       answer_fn=stuck, out=lambda *_: None)
        self.assertEqual(res["stages"]["3"]["status"], runner.PASS)  # this run alone
        with open(os.path.join(data, "NS-01", "latest.json")) as f:
            lat = json.load(f)
        s3 = lat["stages"]["3"]
        self.assertEqual(s3["status"], runner.FAIL)
        self.assertIn("S3_ain1_open_v", s3["failed"])
        self.assertIn("earlier FAIL still open", s3["note"])
        self.assertNotEqual(lat["metrics"]["S3_ain1_open_v"], runner.NOT_TESTED)
        self.assertNotIn("first_pass_0_5", lat)
        csv_p, _ = report.write(data, data)
        with open(csv_p) as f:
            row = list(__import__("csv").DictReader(f))[0]
        self.assertEqual(row["stage_3"], "FAIL")
        self.assertIn("S3_j8_plug_removed", row["not_tested"])

    def test_error_run_keeps_open_fail(self):
        # FAIL, then a --fitted run that ERRORs (early or late), then a --fitted PASS: still FAIL; an attended
        # run that passes the check closes it
        for late in (False, True):
            b = SimBoard()
            b.j8_plug = True
            hw = make_hw(sim=True, sim_board=b)
            data = tempfile.mkdtemp()
            store = ManualStore(os.path.join(data, "NS-01"))
            for k, v in cli.sim_probe_values().items():
                store.put(k, v)
            st3 = [stages.BY_ID["3"]]
            answers = cli.sim_answer_fn(hw)

            def stuck(key, prompt, kind):
                r = answers(key, prompt, kind)
                b.j8_plug = True
                return r

            def latest():
                with open(os.path.join(data, "NS-01", "latest.json")) as f:
                    return json.load(f)["stages"]["3"]
            runner.run_board("NS-01", st3, hw, dict(OPTS), data_root=data, answer_fn=stuck, out=lambda *_: None)
            self.assertEqual(latest()["status"], runner.FAIL)
            real = hw.ads.average
            calls = [0]

            def boom(*a, **k):
                calls[0] += 1
                if not late or calls[0] > 1:
                    raise OSError(121, "Remote I/O error")
                return real(*a, **k)
            hw.ads.average = boom
            runner.run_board("NS-01", st3, hw, dict(OPTS, fitted=True), data_root=data, answer_fn=None,
                             out=lambda *_: None)
            self.assertEqual(latest()["status"], runner.ERROR, late)
            hw.ads.average = real
            runner.run_board("NS-01", st3, hw, dict(OPTS, fitted=True), data_root=data, answer_fn=None,
                             out=lambda *_: None)
            lt = latest()
            self.assertEqual(lt["status"], runner.FAIL, late)
            self.assertIn("S3_ain1_open_v", lt["open_failed"])
            b.j8_plug = False  # fixed board, attended run
            runner.run_board("NS-01", st3, hw, dict(OPTS), data_root=data, answer_fn=cli.sim_answer_fn(hw),
                             out=lambda *_: None)
            self.assertEqual(latest()["status"], runner.PASS, late)
            self.assertEqual(latest()["open_failed"], [])

    def test_fail_only_checks_clear(self):
        # NS-REF unreachable once, then a good run: the open S7a_peer_reachable clears
        data = tempfile.mkdtemp()
        b = SimBoard()
        hw = make_hw(sim=True, sim_board=b)
        b.fault.add("fault_peer_down")
        runner.run_board("NS-01", [stages.BY_ID["7"]], hw, dict(OPTS), data_root=data,
                         answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        b.fault.discard("fault_peer_down")
        runner.run_board("NS-01", [stages.BY_ID["7"]], hw, dict(OPTS), data_root=data,
                         answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        with open(os.path.join(data, "NS-01", "latest.json")) as f:
            st = json.load(f)["stages"]["7a"]
        self.assertEqual((st["status"], st["open_failed"]), (runner.PASS, []))
        # every fail-only check in stage 1 has a pass path in a good run
        _, res, _, _, _ = run([1])
        self.assertTrue(res["metrics"]["S1_driver_bound"])
        self.assertTrue(res["metrics"]["S1_status0_read"])

    def test_fitted_passing_board_not_golden(self):
        b = SimBoard()
        b.j8_plug = True
        hw = make_hw(sim=True, sim_board=b)
        data = tempfile.mkdtemp()
        store = ManualStore(os.path.join(data, "NS-01"))
        for k, v in cli.sim_probe_values().items():
            store.put(k, v)
        runner.run_board("NS-01", [stages.BY_ID[str(i)] for i in range(6)], hw, dict(OPTS, fitted=True),
                         data_root=data, answer_fn=None, out=lambda *_: None)
        with open(os.path.join(data, "NS-01", "latest.json")) as f:
            self.assertNotIn("first_pass_0_5", json.load(f))

    def test_fitted_ask_does_not_wait(self):
        hw = make_hw(sim=True)
        data = tempfile.mkdtemp()
        t0 = time.time()
        status, res = runner.run_board("NS-01", [stages.BY_ID["6"]], hw, dict(OPTS, fitted=True),
                                       data_root=data, answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        self.assertEqual(res["stages"]["6a"]["status"], runner.NEEDS_INPUT)
        self.assertIn("needs a person", res["stages"]["6a"]["note"])
        self.assertLess(time.time() - t0, 5)

    def test_fitted_refuses_person_options(self):
        for extra in ("--detailed", "--overload"):
            with self.assertRaises(SystemExit) as e:
                cli.main(["--data", tempfile.mkdtemp(), "run", "--board", "NS-01", "--sim", "--auto-answer",
                          "--fitted", extra])
            self.assertIn("need a person", str(e.exception.code))

    def test_q12_from_spotter(self):
        data = tempfile.mkdtemp()
        for key, val in (("Q12", "lots"), ("Q12", "OL"), ("Q12", "nan"), ("Q12", "-5"), ("Q99", "88")):
            with self.assertRaises(SystemExit, msg=(key, val)):
                cli.main(["--data", data, "record", "--board", "NS-01", "--key", key, "--value", val,
                          "--source", "spotter console"])
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["--data", data, "record", "--board", "NS-01", "--key", "Q12", "--value", "88",
                      "--source", "spotter console"])
        store = ManualStore(os.path.join(data, "NS-01"))
        self.assertEqual(store.source("Q12"), "spotter console")
        self.assertEqual(store.source("Q3"), "typed")

        def prep(st, b):
            st.put("Q12", "88", source="spotter console")
        _, _, _, d, _ = run([2], prep=prep)
        rd = [x for x in os.listdir(os.path.join(d, "NS-01")) if x.endswith("_s2-2")][0]
        with open(os.path.join(d, "NS-01", rd, "measurements.csv")) as f:
            row = [r for r in f if "S2_current_ma" in r][0]
        self.assertIn("ref Q12 = 88 (spotter console)", row)

    def test_link_budget(self):
        data = tempfile.mkdtemp()
        b = SimBoard()
        hw = make_hw(sim=True, sim_board=b)
        for setup, cable, mbps in (("a", 0.5, 8.9), ("b", 30.0, 4.0)):
            hw.sh.iperf_mbps = mbps
            status, res = runner.run_board("NS-01", [stages.BY_ID["11"]], hw, dict(OPTS, setup=setup, cable_m=cable),
                                           data_root=data, answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
            self.assertEqual(res["stages"]["11" + setup]["status"], runner.PASS)
        report.write(data, data)
        with open(os.path.join(data, "link_budget.csv")) as f:
            rows = list(__import__("csv").DictReader(f))
        got = [(r["port"], float(r["cable_m"]), float(r["udp_tx_max_mbps"])) for r in rows]
        self.assertEqual(got, [("BM1 (J10)", 0.5, 8.5), ("BM2 (J9)", 30.0, 4.0)])
        # a slow link holds the sender back with no loss: the rate saved is the one received (QE S12 PR51 #1)
        hw.sh.iperf_mbps, hw.sh.udp_backpressure = 5.0, True
        _, res = runner.run_board("NS-01", [stages.BY_ID["11"]], hw, dict(OPTS, cable_m=10.0), data_root=data,
                                  answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        self.assertEqual(res["stages"]["11a"]["status"], runner.PASS)
        self.assertEqual(res["metrics"]["S11a_udp_tx_max_mbps"], 5.0)
        self.assertEqual(res["metrics"]["S11a_udp_tx_offered_mbps"], 5.0)
        hw.sh.udp_backpressure = False
        # no rate low enough: the check fails, the row is still kept
        hw.sh.iperf_mbps = 1.0
        _, res = runner.run_board("NS-01", [stages.BY_ID["11"]], hw, dict(OPTS, cable_m=100.0), data_root=data,
                                  answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        self.assertIn("S11a_udp_rate_found", res["stages"]["11a"]["failed"])
        _, res = runner.run_board("NS-01", [stages.BY_ID["11"]], hw, dict(OPTS), data_root=data,
                                  answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        self.assertEqual(res["stages"]["11a"]["status"], runner.ERROR)
        self.assertIn("--cable-m", res["stages"]["11a"]["note"])

    def test_link_budget_needs_ping_and_tcp(self):  # QE S12 PR51 #7: an empty row is not a result
        b = SimBoard()
        hw = make_hw(sim=True, sim_board=b)
        real = hw.sh.run

        def broken(cmd, timeout=120, check=False):
            if cmd.startswith("ping"):
                return 1, "1000 packets transmitted, 0 received, 100% packet loss, time 10s\n"
            if "iperf3" in cmd and "-c" in cmd and "-u" not in cmd:
                return 1, "iperf3: error - unable to connect to server"
            return real(cmd, timeout, check)
        hw.sh.run = broken
        _, res = runner.run_board("NS-01", [stages.BY_ID["11"]], hw, dict(OPTS, cable_m=1.0), data_root=tempfile.mkdtemp(),
                                  answer_fn=cli.sim_answer_fn(hw), out=lambda *_: None)
        self.assertEqual(res["stages"]["11a"]["status"], runner.FAIL)
        self.assertIn("S11a_results_complete", res["stages"]["11a"]["failed"])

    def test_every_hardware_stage_has_a_current_ceiling(self):  # QE S12 PR51 #2
        lim = runner.load_json("limits.json")
        stubs = ("0", "9", "10")  # 0 is typed readings; 9 and 10 are not written yet
        missing = [st.ID for st in stages.ALL if st.ID not in stubs and st.ID not in lim["ceilings_a"]]
        self.assertEqual(missing, [])

    def test_link_budget_overcurrent_aborts(self):
        for sid in (7, 11):
            status, _, _, _, _ = run([sid], opts={"cable_m": 1.0}, fault=["overcurrent_2a"])
            self.assertEqual(status, runner.ABORT, sid)

    def test_leds(self):
        _, res, _, _, _ = run([1], answers={"S1_d8_lit": "no"})
        self.assertIn("S1_d8_lit", res["stages"]["1"]["failed"])
        _, res, _, _, _ = run([1], opts={"fitted": True})
        self.assertEqual(res["metrics"]["S1_d8_lit"], runner.NOT_TESTED)
        self.assertEqual(res["stages"]["1"]["status"], runner.PASS)
        _, res, _, _, lines = run([7])  # one look covers both LEDs: own port blinks, the other stays dark
        self.assertTrue(any("BM1 (D9, east) LED blink" in l and "BM2 (D10, west) stayed dark" in l for l in lines))
        _, res, _, _, _ = run([0], prep=lambda st, b: st.put("Q15", "lit"))
        self.assertIn("Q15", res["stages"]["0"]["failed"])

    def test_bme280_busy_times_out(self):
        class Busy:
            def read_block(self, addr, reg, n):
                return [0x08] * n

            def write_byte(self, addr, reg, val):
                pass
        with self.assertRaises(RuntimeError):
            bme280.Bme280(Busy(), 0x77, sleep=lambda s: None).read()

    def test_logs_written(self):
        _, _, _, data, _ = run([2])
        rd = [d for d in os.listdir(os.path.join(data, "NS-01")) if d.endswith("_s2-2")][0]
        files = set(os.listdir(os.path.join(data, "NS-01", rd)))
        self.assertTrue({"events.jsonl", "measurements.csv", "power.csv", "results.json"} <= files)
        with open(os.path.join(data, "NS-01", rd, "power.csv")) as f:
            self.assertGreater(len(f.readlines()), 10)


class TestWatched(unittest.TestCase):
    def test_overcurrent_during_long_command_aborts_and_kills(self):  # QE S12 #8
        b = SimBoard()
        hw = make_hw(sim=True, sim_board=b)
        d = tempfile.mkdtemp()
        ctx = runner.Ctx("NS-01", d, runner.RunLog(os.path.join(d, "run")), hw, dict(OPTS))
        ctx.stage, ctx.ceiling_a = "7", 0.4
        from shieldtest.stages import common
        common.prepare(ctx)  # INA232 configured, power watch on

        class Job:
            killed = False
            polls = 0

            def poll(self):
                Job.polls += 1
                if Job.polls == 3:
                    b.fault.add("overcurrent")  # load rises while the command runs
                return None

            def kill(self):
                Job.killed = True

            def output(self):
                return ""
        hw.sh.start = lambda cmd: Job()
        with self.assertRaises(runner.Abort):
            ctx.run_watched("iperf3 -c x", timeout=60)
        self.assertTrue(Job.killed)
        ctx.log.close()


class TestWaiting(unittest.TestCase):
    def test_ask_waits_for_record(self):
        data = tempfile.mkdtemp()
        hw = make_hw(sim=True)
        log = runner.RunLog(os.path.join(data, "r"))
        self.addCleanup(log.close)
        ctx = runner.Ctx("NS-01", os.path.join(data, "NS-01"), log, hw,
                         {"no_tty": True, "wait_timeout": 20}, out=lambda *_: None)
        store = ManualStore(os.path.join(data, "NS-01"))
        store.put("S3_j8_plug_on", "old answer")  # stale: recorded before the question

        def later():
            time.sleep(1.5)
            store.put("S3_j8_plug_on", "done")
        threading.Thread(target=later).start()
        t0 = time.time()
        self.assertEqual(ctx.ask("S3_j8_plug_on", "fit plug", "action"), "done")
        self.assertGreater(time.time() - t0, 1.0)
        self.assertIsNone(store.pending())


class TestReport(unittest.TestCase):
    def test_golden_and_flags(self):
        data = tempfile.mkdtemp()
        for i, cur in enumerate([87, 88, 89, 140]):
            b = "NS-%02d" % (i + 1)
            os.makedirs(os.path.join(data, b))
            st = {s: {"status": "PASS", "sim": False} for s in "012345"}
            with open(os.path.join(data, b, "latest.json"), "w") as f:
                m = {"S2_current_ma": cur, "S4_visen_fwd_v": 0.091}
                json.dump({"board": b, "stages": st, "updated": "2027-01-0%dT10:00" % (i + 1),
                           "first_pass_0_5": "2027-01-0%dT10:00" % (i + 1),
                           "golden_metrics": m, "metrics": m}, f)
        csv_p, html_p = report.write(data, data)
        with open(csv_p) as f:
            rows = f.read().splitlines()
        self.assertTrue(rows[4].startswith("NS-04"))
        self.assertIn("S2_current_ma", rows[4].split(",")[-1])   # 140 vs golden 88 +/- 20 %
        self.assertNotIn("S2_current_ma", rows[1].split(",")[-1])
        g, who = report.golden(report._boards(data), load_json("limits.json"))
        self.assertEqual(g["S2_current_ma"], 88)
        self.assertEqual(who, ["NS-01", "NS-02", "NS-03"])


class TestProbePage(unittest.TestCase):
    def test_page_in_sync(self):
        from shieldtest import probepage
        path = os.path.join(os.path.dirname(HERE), "probe.html")
        with open(path) as f:
            self.assertEqual(f.read(), probepage.build(),
                             "probe.html is stale: run python3 -m shieldtest probe-page")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_js_rules_match_python(self):
        from shieldtest import probepage
        html = probepage.build()
        js = html.split("<script>", 1)[1].split("function key()", 1)[0]
        pts = load_json("probe_points.json")["points"]
        cases = [(p["id"], v) for p in pts for v in ("0.4", "12k", "OL", "5.11", "3.31", "ok", "fail", "24", "60")]
        prog = js + "\nconst P=Object.fromEntries(DATA.points.map(p=>[p.id,p]));\n" \
            "console.log(JSON.stringify(%s.map(([i,v])=>evaluate(P[i],v))));" % json.dumps(cases)
        out = subprocess.run(["node", "-e", prog], capture_output=True, text=True, check=True).stdout
        js_res = json.loads(out)
        byid = {p["id"]: p for p in pts}
        py_res = []
        for i, v in cases:
            try:
                py_res.append(s0_probe.evaluate(byid[i], v)[0])
            except ValueError:
                py_res.append(False)
        self.assertEqual(js_res, py_res)


class TestLoopbackAndBare(unittest.TestCase):
    def test_loopback_passes_and_restores(self):
        b = SimBoard()
        hw = make_hw(sim=True, sim_board=b)
        hw.sh.carrier = {"eth0": "0", "eth1": "0"}
        orig = hw.mii.write

        def write(ifn, phy, reg, val):  # the PCS loopback bit brings the simulated link up
            orig(ifn, phy, reg, val)
            hw.sh.carrier[ifn] = "1" if hw.mii.mmd.get((phy, 3, 0x08E6), 0) & 0x4000 else "0"
        hw.mii.write = write
        w = hw.sh.write

        def shwrite(path, value):  # the driver resets the chip when it binds
            w(path, value)
            if path.endswith("adin1110/bind"):
                hw.mii.mmd.clear()
        hw.sh.write = shwrite
        status, res = runner.run_board("NS-01", [stages.BY_ID["12"]], hw, dict(OPTS, bare=True),
                                       data_root=tempfile.mkdtemp(), out=lambda s: None)
        self.assertEqual(status, runner.PASS, res["stages"])
        m = res["metrics"]
        self.assertAlmostEqual(m["S12_p0_oneway_mbps"], 9.84)
        self.assertEqual(m["S12_p0_echo_offered"], 9.0)
        self.assertAlmostEqual(m["S12_both_echo_each_mbps"], 9.0)
        self.assertEqual(hw.mii.mmd.get((1, 1, 0x0834), 0), 0)  # reset with the chip
        self.assertEqual(b.driver, "adin1110")
        self.assertTrue(m["S12_restored"])
        # one port starved while the other runs flat out (board 0037): a total alone must not hide it
        real = hw.ethloop.start

        def starved(ifn, length, echo, mbps=None):
            job = real(ifn, length, echo, mbps)
            stop = job.stop

            def cut():
                r = stop()
                if ifn == "eth1" and (mbps or 9.8) > 4.5:
                    r.update(tx_mbps=0.5, rx_mbps=0.5 if echo else 0.0)
                return r
            job.stop = cut
            return job
        hw.ethloop.start = starved
        status, res = runner.run_board("NS-01", [stages.BY_ID["12"]], hw, dict(OPTS, bare=True),
                                       data_root=tempfile.mkdtemp(), out=lambda s: None)
        self.assertAlmostEqual(res["metrics"]["S12_both_oneway_each_mbps"], 4.0)
        hw.ethloop.start = real
        b.fault.add("loop_corrupt")
        status, res = runner.run_board("NS-01", [stages.BY_ID["12"]], hw, dict(OPTS, bare=True),
                                       data_root=tempfile.mkdtemp(), out=lambda s: None)
        self.assertIn("S12_p0_corrupt", res["stages"]["12"]["failed"])

    def test_loopback_leaves_a_live_link_alone(self):
        hw = make_hw(sim=True, sim_board=SimBoard())
        _, res = runner.run_board("NS-01", [stages.BY_ID["12"]], hw, dict(OPTS), data_root=tempfile.mkdtemp(),
                                  out=lambda s: None)
        self.assertEqual(res["stages"]["12"]["failed"], ["S12_no_live_link"])
        self.assertFalse(any("autoneg off" in c for c in hw.sh.commands))

    def test_loopback_frame_round_trip(self):
        import zlib
        from shieldtest.hw import ethloop as E
        fill = bytes(range(200))
        f = E.build(b"\1" * 6, b"\2" * 6, 7, 42, fill, zlib.crc32(fill))
        self.assertEqual(E.parse(f, 7, len(f)), (42, True))
        self.assertIsNone(E.parse(f, 8, len(f)))
        self.assertEqual(E.parse(f[:-1] + b"\0", 7, len(f)), (42, False))

    def test_bare_run_asks_nothing(self):
        hw = make_hw(sim=True, sim_board=SimBoard())
        hw.sim.motor_load = None
        hw.sim.payload_load = None
        status, res = runner.run_board("NS-01", [stages.BY_ID[i] for i in "345"], hw, dict(OPTS, bare=True),
                                       data_root=tempfile.mkdtemp(), out=lambda s: None)
        self.assertEqual(status, runner.PASS, res["stages"])
        self.assertIn("S4_visen_fwd_v", res["stages"]["4"]["untested"])
        self.assertIn("S5_on_delta_ma", res["stages"]["5"]["untested"])
        self.assertIn("S3_ain1_plug_v", res["stages"]["3"]["untested"])

    def test_power_on_bm1_judges_no_current(self):
        hw = make_hw(sim=True, sim_board=SimBoard())
        hw.sim.motor_load = hw.sim.payload_load = None
        _, res = runner.run_board("NS-01", [stages.BY_ID[i] for i in "345"], hw, dict(OPTS, bare=True, power_bm1=True),
                                  data_root=tempfile.mkdtemp(), out=lambda s: None)
        self.assertEqual({s["status"] for s in res["stages"].values()}, {runner.PASS})
        for k in ("S4_base_ma", "S4_bare_delta_fwd_ma", "S5_bare_on_delta_ma", "S5_off_delta_ma"):
            self.assertEqual(res["metrics"][k], runner.NOT_TESTED)
            self.assertIn(k, res["stages"][k[1]]["untested"])
        self.assertEqual(res["stages"]["4"]["untested"].count("S4_input_delta_ma"), 1)

    def test_bare_catches_a_load_that_should_not_be_there(self):
        hw = make_hw(sim=True, sim_board=SimBoard())  # 22 ohm on J7, 1 kohm on J5
        _, res = runner.run_board("NS-01", [stages.BY_ID[i] for i in "45"], hw, dict(OPTS, bare=True, **{"continue": True}),
                                  data_root=tempfile.mkdtemp(), out=lambda s: None)
        self.assertIn("S4_bare_visen_fwd_v", res["stages"]["4"]["failed"])
        self.assertIn("S5_bare_on_delta_ma", res["stages"]["5"]["failed"])

    def test_payload_fault_reads_low_when_off(self):
        # board 0037: ~PAYLOAD_FAULT is low with the payload off, as the TPS26621 datasheet says (FLT in shutdown)
        status, res, _, _, _ = run([5])
        self.assertEqual(status, runner.PASS, res["stages"])
        self.assertTrue(res["metrics"]["S5_fault_low_off"])
        self.assertEqual(res["metrics"]["S5_toggle_faults"], 0)
        self.assertAlmostEqual(res["metrics"]["S5_fault_release_ms"], 140, delta=10)


class TestQePr54(unittest.TestCase):
    def test_failed_restore_never_hides_an_abort(self):
        hw = make_hw(sim=True, sim_board=SimBoard())
        hw.sh.carrier = {"eth0": "0", "eth1": "0"}
        real = hw.sh.write

        def stuck(path, value):
            if path.endswith("adin1110/unbind"):
                raise OSError(5, "unbind")
            real(path, value)
        hw.sh.write = stuck

        def start(*a, **k):
            hw.sim.fault.add("overcurrent")
            return ethloop_start(*a, **k)
        ethloop_start, hw.ethloop.start = hw.ethloop.start, start
        orig = hw.mii.write

        def write(ifn, phy, reg, val):
            orig(ifn, phy, reg, val)
            hw.sh.carrier[ifn] = "1" if hw.mii.mmd.get((phy, 3, 0x08E6), 0) & 0x4000 else "0"
        hw.mii.write = write
        _, res = runner.run_board("NS-01", [stages.BY_ID[i] for i in ("12", "3")], hw,
                                  dict(OPTS, bare=True, **{"continue": True}), data_root=tempfile.mkdtemp(),
                                  out=lambda s: None)
        self.assertEqual(res["stages"]["12"]["status"], runner.ABORT)
        self.assertIn("S12_restored", res["stages"]["12"]["failed"])
        self.assertNotIn("3", res["stages"])

    def test_slow_soft_start_on_a_later_toggle_fails(self):
        b = SimBoard()
        real, n = b.write_pin, []

        def write_pin(pin, level):
            was = b.gpio.get(pin)
            real(pin, level)
            if pin == pins.PAYLOAD_EN and level == 1 and was != 1:
                n.append(1)
                if len(n) == 10:
                    b.payload_on_t += 0.3
        b.write_pin = write_pin
        _, res, _, _, _ = run([5], board=b)
        self.assertEqual(res["stages"]["5"]["failed"], ["S5_fault_release_max_ms"])

    def test_vbus_dip_during_soft_start_fails(self):
        b = SimBoard()
        hw = make_hw(sim=True, sim_board=b)
        bus = hw.ina.bus_v
        hw.ina.bus_v = lambda: 20.0 if b.gpio.get(pins.PAYLOAD_EN) == 1 \
            and b.clock.monotonic() - b.payload_on_t < 0.05 else bus()
        _, res = runner.run_board("NS-01", [stages.BY_ID["5"]], hw, dict(OPTS, fitted=True),
                                  data_root=tempfile.mkdtemp(), out=lambda s: None)
        self.assertEqual(res["stages"]["5"]["failed"], ["S5_min_vbus_v"])

    def config_mac(self, text, *args, answer=""):
        p = os.path.join(tempfile.mkdtemp(), "config.txt")
        with open(p, "w") as f:
            f.write(text)
        r = self.again(p, *args, answer=answer)
        return p, r

    def again(self, p, *args, answer=""):
        return subprocess.run([sys.executable, os.path.join(os.path.dirname(HERE), "pi", "config_mac.py"), p,
                               "0200abcdef12"] + list(args), input=answer, capture_output=True, text=True)

    def test_config_mac(self):
        def read(p):
            with open(p) as f:
                return f.read()
        text = "a=1\ndtoverlay=adin2111-shield,speed=10000000\n[all]\n"
        p, r = self.config_mac(text, answer="n\n")
        self.assertEqual((r.returncode, read(p)), (1, text))
        self.assertIn("old: dtoverlay=adin2111-shield,speed=10000000", r.stdout)
        r = self.again(p, answer="y\n")
        new = "a=1\ndtoverlay=adin2111-shield,speed=10000000,mac=0200abcdef12\n[all]\n"
        self.assertEqual((r.returncode, read(p)), (0, new))
        with open(p, "w") as f:  # a second edit keeps the first backup
            f.write(new.replace("0200abcdef12", "020000000001"))
        self.assertEqual(self.again(p, "--yes").returncode, 0)
        self.assertEqual((read(p), read(p + ".before-mac")), (new, text))
        self.assertIn("already", self.again(p).stdout)
        text = "#dtoverlay=adin2111-shield\ndtoverlay=adin2111-shield-old\n"
        p, r = self.config_mac(text, "--yes")
        self.assertEqual((r.returncode, read(p)), (3, text))
        text = "dtoverlay=adin2111-shield # note\n"  # QE round 2: a note would swallow the parameter
        p, r = self.config_mac(text, "--yes")
        self.assertEqual((r.returncode, read(p)), (1, text))


if __name__ == "__main__":
    unittest.main()
