"""Speed and loss over one port: a fixed number of messages in flight, each answered (looped back, or echoed by a node)."""

import gc
import os
import struct
import time

CHECK_MS = 250


class LoopFrames:
    """Ethernet frames for a port in loopback, recognised when they come back."""

    def __init__(self, length=1514):
        self.payload = os.urandom(length - 18)
        self.frame = bytearray(b"\x02\0\0\0\x21\x11" b"\x02\0\0\0\x21\x11" b"\x88\xb5" b"\0\0N6" + self.payload)
        self.size = length

    def request(self, seq):
        self.frame[14], self.frame[15] = seq & 0xFF, seq >> 8
        return self.frame

    def match(self, f):
        if len(f) < 18 or f[12] != 0x88 or f[13] != 0xB5 or f[16:18] != b"N6":
            return None
        return f[14] | f[15] << 8, f[18:] == self.payload


class EchoMessages:
    """Bristlemouth echo requests to one node. size = echo payload bytes, as in bm/bench.py on the Pi."""

    def __init__(self, bcmp, node, target, size):
        self.bcmp, self.size = bcmp, size
        self.echo = bcmp.Echo(node, target, 0x4E36, os.urandom(size))
        self.request = self.echo.request

    def match(self, f):
        m = self.bcmp.parse(f)
        return m and self.echo.reply(m[0], m[2])


def clean(r):
    """Enough to call a run good: something came back, nothing damaged, under 1 % unanswered."""
    return r["ok"] > 0 and r["damaged"] == 0 and r["lost"] <= r["sent"] / 100


def run(adin, port, traffic, window, seconds, tick=None, timeout_ms=500):
    """-> dict. tick(): called about every 250 ms, for heartbeats. Raises AdinError if the shield loses power."""
    ports = (port,)
    waiting = {}
    sent = ok = damaged = lost = late = other = seq = 0
    drops0 = adin.counters(port)["rx_full"]
    gc.collect()
    ms, diff = time.ticks_ms, time.ticks_diff
    t0 = last = t_ok = ms()
    while True:
        now = ms()
        sending = diff(now, t0) < seconds * 1000
        if sending and len(waiting) < window and adin.send(port, traffic.request(seq)):
            waiting[seq] = now
            seq = (seq + 1) & 0xFFFF
            sent += 1
        got = adin.recv(ports)
        if got:
            r = traffic.match(got[1])
            if r is None:
                other += 1
            elif waiting.pop(r[0], None) is None:
                late += 1
            elif r[1]:
                ok += 1
                t_ok = now
            else:
                damaged += 1
        if diff(now, last) >= CHECK_MS or (not sending and not got):
            if diff(now, last) >= CHECK_MS:
                last = now
                adin.check()
                if tick:
                    tick()
            for s in [s for s, t in waiting.items() if diff(now, t) > timeout_ms]:
                del waiting[s]
                lost += 1
            if not sending and not waiting:
                break
    adin.check()
    s = max(diff(t_ok, t0), 1) / 1000
    return {"size": traffic.size, "window": window, "seconds": s, "sent": sent, "ok": ok, "lost": lost, "damaged": damaged,
            "late": late, "other": other, "mbps": ok * traffic.size * 8 / s / 1e6,
            "chip_full": adin.counters(port)["rx_full"] - drops0}


def line(r):
    return ("%4d bytes, %2d in flight: %6.3f Mbit/s each way, sent %d, unanswered %d (%.3f %%), damaged %d, "
            "dropped in the chip %d" % (r["size"], r["window"], r["mbps"], r["sent"], r["lost"],
                                        100 * r["lost"] / max(r["sent"], 1), r["damaged"], r["chip_full"]))
