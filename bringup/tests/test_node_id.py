"""bm/node_id.py: the node ID made from the Pi's serial number."""

import importlib.util
import os
import unittest

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "bm", "node_id.py")
spec = importlib.util.spec_from_file_location("node_id", PATH)
N = importlib.util.module_from_spec(spec)
spec.loader.exec_module(N)


class TestNodeId(unittest.TestCase):
    def test_hash_is_fnv_1a(self):  # published test vectors, with the standard start value
        self.assertEqual(N.fnv_64a(b"a", 0xCBF29CE484222325), 0xAF63DC4C8601EC8C)
        self.assertEqual(N.fnv_64a(b"foobar", 0xCBF29CE484222325), 0x85944171F73967E8)

    def test_node_id(self):
        a, b = N.node_id("00000000abcdef12\0"), N.node_id("00000000abcdef13\0")
        self.assertEqual(a, N.node_id("00000000ABCDEF12"))
        self.assertNotEqual(a, b)
        for bad in ("", "0" * 16, "abc", "zz000000abcdef12"):
            self.assertRaises(ValueError, N.node_id, bad)
