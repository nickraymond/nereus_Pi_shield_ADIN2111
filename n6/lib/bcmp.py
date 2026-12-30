"""Just enough Bristlemouth to test a link: heartbeats, and echo messages any Bristlemouth node answers.

Frames as bm_core builds them (network/bm_linux.c, bcmp/messages.h, f06b3b4 or later): Ethernet, IPv6, next header 0xBC,
a 13-byte little-endian BCMP header. Not a Bristlemouth stack: no pub/sub, no neighbour table, no forwarding.
"""

import struct

HEARTBEAT, ECHO_REQUEST, ECHO_REPLY = 1, 2, 3
ALL_NODES, NEIGHBOURS = b"\xff\x03" + bytes(13) + b"\x01", b"\xff\x02" + bytes(13) + b"\x01"
_BODY = 14 + 40 + 13


def node_id(unique):
    """64-bit FNV-1a from 0 over the processor's unique ID: how Sofar's motes make theirs (see bm/node_id.py)."""
    h = 0
    for b in unique:
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def sum16(data, s=0):
    """Ones' complement sum of big-endian 16-bit words, not inverted."""
    n = len(data)
    for i in range(0, n - 1, 2):
        s += data[i] << 8 | data[i + 1]
    if n & 1:
        s += data[n - 1] << 8
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return s


def build(node, kind, body, dst, port=0):
    """-> bytearray. port: the port it leaves on, for link-local messages (the spec puts it in the source address)."""
    size = 13 + len(body)
    f = bytearray(54 + size)
    f[0:6] = b"\x33\x33" + dst[12:16]
    struct.pack_into(">HIH", f, 6, (node >> 32 & 0xFFFF | 0x0200) & 0xFEFF, node & 0xFFFFFFFF, 0x86DD)
    struct.pack_into(">IHBB", f, 14, 0x60000000, size, 0xBC, 64)
    f[22:24] = b"\xfe\x80"
    f[24] = port
    struct.pack_into(">Q", f, 30, node)
    f[38:54] = dst
    struct.pack_into("<H", f, 54, kind)
    f[_BODY:] = body
    struct.pack_into(">H", f, 56, ~sum16(memoryview(f)[22:], size + 0xBC) & 0xFFFF)
    return f


def heartbeat(node, uptime_us, port):
    return build(node, HEARTBEAT, struct.pack("<QI", uptime_us, 10), NEIGHBOURS, port)


def parse(f):
    """-> (kind, sender's node ID, body) or None if it isn't BCMP. The checksum isn't checked here."""
    if len(f) < _BODY or f[12] != 0x86 or f[13] != 0xDD or f[20] != 0xBC:
        return None
    size = f[18] << 8 | f[19]
    if size < 13 or 54 + size > len(f):
        return None
    return f[54] | f[55] << 8, struct.unpack_from(">Q", f, 30)[0], f[_BODY:54 + size]


def checksum_ok(f):
    size = f[18] << 8 | f[19]
    return sum16(f[22:54 + size], size + 0xBC) == 0xFFFF


class Echo:
    """Echo requests to one node, built once: only the sequence number and the checksum change per message."""

    def __init__(self, node, target, stream, payload):
        self.payload = payload
        self.stream = stream
        self.frame = build(node, ECHO_REQUEST, struct.pack("<QHHH", target, stream, 0, len(payload)) + payload, ALL_NODES)
        self._sum0 = ~(self.frame[56] << 8 | self.frame[57]) & 0xFFFF  # sum with sequence number 0

    def request(self, seq):
        """seq 0-65535. The same buffer every time."""
        f = self.frame
        f[_BODY + 10], f[_BODY + 11] = seq & 0xFF, seq >> 8
        # body starts at an odd offset (67 - 22 = 45 bytes in), so byte 10 of it is a low byte, byte 11 a high one
        s = self._sum0 + (seq & 0xFF) + (seq >> 8 << 8)
        s = (s & 0xFFFF) + (s >> 16)
        s = ~s & 0xFFFF
        f[56], f[57] = s >> 8, s & 0xFF
        return f

    def reply(self, kind, body):
        """-> (sequence number, payload intact) or None if it is not an answer to us."""
        if kind != ECHO_REPLY or len(body) < 14:
            return None
        stream, seq, n = struct.unpack_from("<HHH", body, 8)
        if stream != self.stream:
            return None
        return seq, n == len(self.payload) and body[14:14 + n] == self.payload
