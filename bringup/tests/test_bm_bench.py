"""bm/bench.py: reading the apps' lines, and the comparison table with a run that lost its link half way."""

import importlib.util
import os
import sys
import unittest
from unittest import mock

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "bm", "bench.py")
spec = importlib.util.spec_from_file_location("bm_bench", PATH)
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)
sys.path.insert(0, os.path.dirname(PATH))
spec = importlib.util.spec_from_file_location("bm_loss", os.path.join(os.path.dirname(PATH), "loss.py"))
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

ECHO = ("t INFO  [echo_speed node=0x0b02] ECHO step size=1400 window=12 mbps=9.120 msgs_per_s=814.3 sent=1000 ok=998 "
        "timeout=2 corrupt=0 late=0 tx_err=0 rtt_avg_ms=14.10 rtt_max_ms=30.00\nECHO done\n")
FILE = "t INFO [x] FE done bytes=12000000 secs=10.95 mbps=8.750 kBps=1094.0 resends=1 damaged=0 identical=yes\n"


class TestBench(unittest.TestCase):
    def test_spoiled_register_reads(self):
        """Reads seen on 0037 under full traffic; the true value is 32."""
        for reads in ([32, 44, 6, 32, 32], [32, 16406, 6, 32, 32], [32, 32, 32, 16406, 6], [0, 6, 32, 32, 32]):
            left = list(reads)
            mii = mock.Mock(mmd_read=lambda *a: left.pop(0))
            self.assertEqual(B.mse_raw(mii, mock.Mock(), "eth0"), 32)

    def test_parse(self):
        e = B.parse_echo(ECHO)
        self.assertEqual((len(e), e[0]["size"], e[0]["mbps"], e[0]["loss_pct"]), (1, 1400, 9.12, 0.2))
        f = B.parse_file(FILE)
        self.assertEqual((f["secs"], f["resends"], f["identical"]), (10.95, 1, True))
        self.assertFalse(B.parse_file(FILE.replace("yes", "NO"))["identical"])
        self.assertIn("failed", B.parse_file("t FE FAILED: got 1 of 2 pieces"))

    def test_lost_at(self):
        line = "t INFO  [echo_speed node=0xaba9c1d16027863a] ECHO lost_at_s=1.0335,2.5\n"
        self.assertEqual(L.lost_at(ECHO + line + line), [1.0335, 2.5, 1.0335, 2.5])

    def test_socket_drops(self):
        line = "p_raw UNCONN 0 0 ipv6:eth0 * skmem:(r0,rb212992,t0,tb212992,f0,w0,o0,bl0,d%d)\n"
        self.assertEqual(L.socket_drops(line % 0 + line % 37), 37)
        self.assertEqual(L.socket_drops(""), 0)

    def test_soak_summary(self):
        row = {"mbps": 9.1, "sent": 1000, "ok": 999, "corrupt": 0, "link_downs": 0, "port_errors": 0, "sqi": 7, "temp_c": 50.0,
               "vbus_v": 23.8}
        t = B.soak_summary([row, dict(row, mbps=0.0, sent=0, ok=0, sqi=None, link_downs=1, temp_c=61.0)], 3)
        self.assertIn("SOAK 2 of 3 min", t)
        self.assertIn("1 of 1000 unanswered (0.100 %), 0 corrupt, link downs 1", t)
        self.assertIn("SQI 7-7, 50.0-61.0 C", t)
        self.assertIn("nothing measured", B.soak_summary([], 3))
        self.assertEqual(B.soak_faults([row, row], 2), [])
        self.assertEqual(B.soak_faults([row, dict(row, link_downs=1)], 2), ["link went down"])
        self.assertEqual(B.soak_faults([row, dict(row, ok=900, corrupt=2)], 3),
                         ["not every minute measured", "corrupt messages", "a minute with over 1 % unanswered"])
        self.assertEqual(B.soak_faults([dict(row, sent=0, ok=0)], 1), ["a minute with over 1 % unanswered"])

    def test_table(self):
        full = {"at": "2026-12-29T20:00:00+00:00", "label": "short", "cable_m": 1.0, "link_up_s": [1.1, 1.3, 1.2],
                "before": {"sqi": 7, "mse_raw": 9, "vbus_v": 23.8}, "after": {"sqi": 7, "mse_raw": 9, "vbus_v": 23.8},
                "echo": B.parse_echo(ECHO), "echo_long": B.parse_echo(ECHO)[0], "file": [B.parse_file(FILE)] * 3,
                "port_errors": {"rx_errors": 0}}
        half = {"at": "2026-12-29T20:30:00+00:00", "label": "20m", "cable_m": 20.0, "link_up_s": [None], "echo": [],
                "echo_long": None, "file": [{"failed": "x"}]}
        t = B.table([full, half])
        self.assertIn("| Echo 1400 bytes (Mbit/s) | 9.12 | - |", t)
        self.assertIn("| Files identical | 3 of 3 | 0 of 1 |", t)
        self.assertIn("| Link up (s, median) | 1.2 | - |", t)
