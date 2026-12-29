"""Frame load through one ADIN port's own loopback: raw Ethernet frames out of a netdev and, when addressed to
the port itself, back in. Used by stage 12 (nothing leaves the chip, so it is not a cable test).

Python threads, one sender and one receiver per port. At 1514 bytes a full 10BASE-T1L link is only ~810 frames/s,
which a Pi Zero 2 W can handle; at 64 bytes (14880 frames/s) the Pi is the limit, not the chip.
"""

import os
import re
import socket
import struct
import threading
import time
import zlib

ETHERTYPE = 0x88B5           # IEEE 802 local experimental
MAGIC = b"NLB1"
HDR = struct.Struct("!4sIII")  # magic, run id, sequence, crc32 of the filler
NOT_OURS = bytes.fromhex("02000000fffe")  # unicast nobody has: the MAC filter drops the looped frame in the chip
SOL_PACKET, PACKET_STATISTICS = 263, 6
SO_RCVBUFFORCE = 33
DRAIN_S = 0.5


def mac_of(ifname):
    with open("/sys/class/net/%s/address" % ifname) as f:
        return bytes.fromhex(re.sub("[^0-9a-f]", "", f.read().lower()))


def tx_counters(ifname):
    out = []
    for n in ("tx_packets", "tx_bytes"):
        with open("/sys/class/net/%s/statistics/%s" % (ifname, n)) as f:
            out.append(int(f.read()))
    return out


def build(dst, src, run_id, seq, filler, crc):
    return dst + src + struct.pack("!H", ETHERTYPE) + HDR.pack(MAGIC, run_id, seq, crc) + filler


def parse(frame, run_id, length):
    """-> (sequence, intact) or None for a frame that is not part of this run."""
    if len(frame) < 14 + HDR.size:
        return None
    magic, rid, seq, crc = HDR.unpack_from(frame, 14)
    if magic != MAGIC or rid != run_id:
        return None
    return seq, len(frame) == length and zlib.crc32(frame[14 + HDR.size:]) == crc


class Load:
    """One running load on one port. stop() -> dict of what was sent, handed to the chip and received."""

    def __init__(self, ifname, length, echo, mbps):
        self.ifname, self.length, self.echo, self.mbps = ifname, length, echo, mbps
        self.run_id = int.from_bytes(os.urandom(4), "big")
        mac = mac_of(ifname)
        self.dst, self.src = (mac if echo else NOT_OURS), mac
        self.tx = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)  # protocol 0: receives nothing
        self.tx.bind((ifname, 0))
        self.tx.settimeout(0.5)
        self.rx = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETHERTYPE))
        self.rx.setsockopt(socket.SOL_SOCKET, SO_RCVBUFFORCE, 8 << 20)
        self.rx.bind((ifname, ETHERTYPE))
        self.rx.settimeout(0.1)
        self.sent = self.good = self.bad = self.dup = 0
        self.seen = set()
        self.error = None
        self._stop_tx, self._stop_rx = threading.Event(), threading.Event()
        self.c0, self.t0 = tx_counters(ifname), time.monotonic()
        self._rt = threading.Thread(target=self._guard, args=(self._recv,), daemon=True)
        self._tt = threading.Thread(target=self._guard, args=(self._send,), daemon=True)
        self._rt.start()
        self._tt.start()

    def _guard(self, fn):
        try:
            fn()
        except Exception as e:  # shown by stop(): a dead thread must not look like a slow link
            self.error = "%s: %s" % (type(e).__name__, e)

    def _send(self):
        filler = os.urandom(self.length - 14 - HDR.size)
        crc = zlib.crc32(filler)
        gap = self.length * 8 / (self.mbps * 1e6) if self.mbps else 0.0
        while not self._stop_tx.is_set():
            if gap:
                ahead = self.t0 + self.sent * gap - time.monotonic()
                if ahead > 0:
                    time.sleep(ahead)
            try:
                self.tx.send(build(self.dst, self.src, self.run_id, self.sent, filler, crc))
            except (socket.timeout, BlockingIOError):
                continue
            except OSError as e:
                if e.errno == 105:  # ENOBUFS: queue full, try again
                    time.sleep(0.001)
                    continue
                raise
            self.sent += 1

    def _recv(self):
        while not self._stop_rx.is_set():
            try:
                got = parse(self.rx.recv(2048), self.run_id, self.length)
            except socket.timeout:
                continue
            if got is None:
                continue
            seq, ok = got
            if not ok:
                self.bad += 1
            elif seq in self.seen:
                self.dup += 1
            else:
                self.seen.add(seq)
                self.good += 1

    def stop(self):
        t1, c1, g1 = time.monotonic(), tx_counters(self.ifname), self.good
        self._stop_tx.set()
        self._tt.join(5)
        time.sleep(DRAIN_S)  # frames still queued or in the chip
        self._stop_rx.set()
        self._rt.join(5)
        drops = struct.unpack("II", self.rx.getsockopt(SOL_PACKET, PACKET_STATISTICS, 8))[1]
        handed = tx_counters(self.ifname)[0] - self.c0[0]
        self.tx.close()
        self.rx.close()
        s = t1 - self.t0
        return {"seconds": s, "sent": self.sent, "to_chip": handed, "received": self.good, "corrupt": self.bad,
                "duplicate": self.dup, "pi_drops": drops, "error": self.error,
                "tx_mbps": (c1[1] - self.c0[1]) * 8 / s / 1e6, "rx_mbps": g1 * self.length * 8 / s / 1e6}


class EthLoop:
    def start(self, ifname, length=1514, echo=True, mbps=None):
        return Load(ifname, length, echo, mbps)


class SimEthLoop:
    """Coarse model: the port carries at most 9.84 Mbit/s of frame; frames above `echo_max` get lost on the way back."""

    def __init__(self, board):
        self.b = board
        self.echo_max = 9.0

    def start(self, ifname, length=1514, echo=True, mbps=None):
        loop, t0 = self, self.b.clock.monotonic()

        class Run:
            def stop(self):
                s = loop.b.clock.monotonic() - t0
                tx = min(mbps or 99.0, 9.84)
                rx = min(tx, loop.echo_max) if echo else 0.0
                n = int(tx * 1e6 * s / 8 / length)
                back = int(round(n * rx / tx))
                bad = 3 if echo and "loop_corrupt" in loop.b.fault else 0
                return {"seconds": s, "sent": n, "to_chip": n, "received": back - bad, "corrupt": bad, "duplicate": 0,
                        "pi_drops": 0, "error": None, "tx_mbps": tx, "rx_mbps": rx}
        return Run()
