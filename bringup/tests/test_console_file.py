"""bm/console_file.py: a file back from console lines, with noise, wraps, a lost and a damaged piece."""

import base64
import importlib.util
import os
import unittest
import zlib

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "bm", "console_file.py")
spec = importlib.util.spec_from_file_location("console_file", PATH)
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)


def lines(d, chunk=100, crc=None):
    crc = zlib.crc32(d) if crc is None else crc
    parts = [d[i:i + chunk] for i in range(0, len(d), chunk)]
    return [b"@V%08x%06x%s*%08x@" % (crc, n, base64.b64encode(p), zlib.crc32(p)) for n, p in enumerate(parts)]


class TestConsoleFile(unittest.TestCase):
    def setUp(self):
        self.a, self.b = os.urandom(450), os.urandom(450)

    def rebuild(self, log, d, pieces=5):
        return C.rebuild(log, pieces, len(d), zlib.crc32(d))

    def test_noise_wraps_and_damage(self):
        l = lines(self.a)
        log = b"noise 12:00 | " + l[0] + b"\r\n" + l[1][:50] + b"\r\n" + l[1][50:] + b"\nbridge: 23.9 V\n" + b"\n".join(l[2:])
        self.assertEqual(self.rebuild(log, self.a)[0], self.a)
        hurt = log.replace(l[3], l[3][:40] + (b"A" if l[3][40:41] != b"A" else b"B") + l[3][41:])
        out, text = self.rebuild(hurt, self.a)
        self.assertIsNone(out)
        self.assertIn("damaged 1\nmissing: 3", text)
        self.assertEqual(self.rebuild(hurt + l[3], self.a)[0], self.a)  # resent

    def test_earlier_transfer_fills_no_gap(self):  # QE PR 56 #1a
        la, lb = lines(self.a), lines(self.b)
        out, text = self.rebuild(b"\n".join(la + lb[:2] + lb[3:]), self.b)
        self.assertIsNone(out)
        self.assertIn("missing: 2", text)

    def test_cut_off_file_is_not_complete(self):  # QE PR 56 #1b
        out, text = self.rebuild(b"\n".join(lines(self.a)[:3]), self.a, pieces=3)
        self.assertIsNone(out)
        self.assertIn("NOT the file", text)
