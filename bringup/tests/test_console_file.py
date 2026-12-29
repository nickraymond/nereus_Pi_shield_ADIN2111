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


def line(n, d):
    return b"@V%06x%s*%08x@" % (n, base64.b64encode(d), zlib.crc32(d))


class TestConsoleFile(unittest.TestCase):
    def test_collect(self):
        a, b, c = os.urandom(100), os.urandom(99), os.urandom(7)
        lb = line(1, b)
        log = b"noise 12:00 | " + line(0, a) + b"\r\n" + lb[:50] + b"\r\n" + lb[50:] + b"\nbridge: 23.9 V\n"
        self.assertEqual(C.collect(log), ({0: a, 1: b}, 0))
        hurt = line(2, c).replace(b"*", b"*0", 1)[:-2] + b"@"
        self.assertEqual(C.collect(log + hurt), ({0: a, 1: b}, 1))
