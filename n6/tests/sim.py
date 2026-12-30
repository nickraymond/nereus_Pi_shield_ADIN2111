"""A simulated ADIN2111 and the N6 pins around it, strict about what the real parts would punish.

Written from adin1110.c and the datasheet facts in DESIGN, not from n6/lib, so a shared mistake is less likely. It proves the
logic, never the timing or the wiring. Runs under CPython and MicroPython.
"""

import struct
import time

now_ms = [0]


def crc(data):
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c << 1 ^ 7) & 0xFF if c & 0x80 else c << 1
    return c


class Chip:
    ID = 0x0283BCA1

    def __init__(self):
        self.vddio = False
        self.dead = False       # lost its supply while in use
        self.flip_reads = 0     # damage the CRC of this many register reads
        self.drop_every = 0     # receive buffer 'full' for every nth frame
        self.neighbour = None   # callable(frame) -> list of frames
        self.cabled = (True, False)
        self.log = []
        self.reset()

    def reset(self):
        self.ready_reads = 2    # reads that fail before the chip answers after a reset
        self.regs = {0x01: self.ID, 0x04: 0x6, 0x06: 0x800, 0x3E: 0x02222222, 0x32: 0x7FF, 0x08: 0x40, 0x0D: 0xFFFFFFFF}
        self.phy = [{(7, 0x200): 0x1000, (7, 0x204): 0x3000, (0x1E, 0x8812): p, (0x1E, 0x8C56): 0xFE, (0x1E, 0x8C82): 0x8E80,
                     (1, 0x834): 2, (3, 0x8E6): 0, (7, 0x8000): 0} for p in (0, 1)]
        self.mmd = [[0, 0], [0, 0]]
        self.rx = [[], []]
        self.tx_size = None
        self.selected = False
        self.buf = b""

    # PHY
    def link(self, p):
        r = self.phy[p]
        if r[(0x1E, 0x8812)] & 1:
            return False
        if r[(3, 0x8E6)] & 0x4000:
            return bool(r[(7, 0x8000)] & 1 and not r[(7, 0x200)] & 0x1000 and r[(1, 0x834)] & 0x400F == 0x4002)
        return self.cabled[p] and bool(r[(7, 0x200)] & 0x1000)

    def mdio(self, v):
        assert v >> 28 & 3 == 1, "only clause 22 works here"
        op, p, reg, data = v >> 26 & 3, (v >> 21 & 31) - 1, v >> 16 & 31, v & 0xFFFF
        assert p in (0, 1), "no such PHY"
        m, r = self.mmd[p], self.phy[p]
        if op == 1:
            if reg == 0x0D:
                m[0] = data
            elif m[0] & 0x4000:
                key = (m[0] & 31, m[1])
                r[key] = data
                if key == (0x1E, 0x8810) and data & 1:
                    self.regs[0x3E] = 0x02222222  # seen on board 0037: the PHY reset undoes the buffer split
                    r[key] = 0
            else:
                m[1] = data
            out = data
        else:
            assert op == 3 and reg == 0x0E and m[0] & 0x4000
            key = (m[0] & 31, m[1])
            if key == (1, 1):
                out = 4 if self.link(p) else 0
            elif key == (0x1E, 0x8818):
                out = 1 | (r[(0x1E, 0x8812)] & 1) << 1
            elif key == (1, 0x830B):
                out = 0x20
            else:
                out = r.get(key, 0)
        self.regs[0x20] = 0x80000000 | v & 0x7FFF0000 | out

    # frames
    def arrive(self, p, frame):
        self.count(p, 0xA0)
        if self.drop_every and self.regs[0xA0 + 0x30 * p] % self.drop_every == 0:
            self.count(p, 0xAC)
            return
        assert self.regs[0x06] & (0x1004 if p else 0x4), "frames not forwarded to the host"
        self.rx[p].append(bytes(frame))

    def count(self, p, reg):
        reg += 0x30 * p
        self.regs[reg] = self.regs.get(reg, 0) + 1

    def transmit(self, data):
        size = self.tx_size
        self.tx_size = None
        assert size is not None, "frame without TX_FSIZE"
        assert len(data) == (size + 3) // 4 * 4, "TX_FSIZE %d, got %d bytes" % (size, len(data))
        assert not any(data[size:]), "padding not zero"
        assert size >= 62, "shorter than Ethernet allows"
        assert self.regs[0x04] & 0x8000 and self.regs[0x06] & 0x20, "not started"
        p = struct.unpack(">H", data[:2])[0]
        f = data[2:size]
        self.count(p, 0xA8)
        if not self.link(p):
            return
        if self.phy[p][(3, 0x8E6)] & 0x4000:
            self.arrive(p, f)
        elif self.neighbour:
            for a in self.neighbour(f):
                self.arrive(p, a)

    # SPI
    def value(self, reg):
        if reg == 0x09:
            v = self.regs.get(9, 0)
            return v | (0x10 if self.rx[0] else 0) | (0x20000 if self.rx[1] else 0)
        if reg in (0x90, 0xC0):
            q = self.rx[reg == 0xC0]
            return len(q[0]) + 6 if q else 0
        return self.regs.get(reg, 0)

    def select(self, on):
        if self.selected and not on:
            self.finish()
        self.buf, self.selected = b"", on

    def clock(self, data):
        """What the chip answers to these bytes, given everything since CS went low."""
        if self.dead:
            return bytes(len(data))  # MISO is pulled down
        assert self.selected, "SPI without CS"
        assert self.vddio, "SPI into an unpowered chip"
        start = len(self.buf)
        self.buf += bytes(data)
        b = self.buf
        out = bytearray(len(b))
        assert b[0] & 0x80, "not a control command"
        if not b[0] & 0x20 and len(b) > 4:
            assert crc(b[:2]) == b[2], "bad header CRC"
            reg = (b[0] & 0x1F) << 8 | b[1]
            if self.ready_reads:
                self.ready_reads -= 1
                return bytes(len(data))
            if reg in (0x91, 0xC1):
                f = self.rx[reg == 0xC1].pop(0)
                d = b"\0\0" + f + b"FCS!"
                d += bytes(-len(d) % 4)
                assert len(b) - 4 == len(d), "read %d of a %d byte frame" % (len(b) - 4, len(d))
                out[4:] = d
            else:
                assert len(b) == 9, "register read of %d bytes" % len(b)
                d = struct.pack(">I", self.value(reg))
                out[4:] = d + bytes((crc(d) ^ (1 if self.flip_reads else 0),))
                self.flip_reads -= self.flip_reads > 0
        return bytes(out[start:])

    def finish(self):
        b = self.buf
        if not b or not b[0] & 0x20:
            return
        assert crc(b[:2]) == b[2], "bad header CRC"
        reg, d = (b[0] & 0x1F) << 8 | b[1], b[3:]
        if reg == 0x31:
            return self.transmit(d)
        assert len(d) == 5 and crc(d[:4]) == d[4], "bad data CRC"
        v = struct.unpack(">I", d[:4])[0]
        if reg == 0x30:
            self.tx_size = v
        elif reg == 0x20:
            self.mdio(v)
        elif reg == 0x3E:
            assert not self.regs[0x04] & 0x8000, "FIFO_SIZE after SYNC"
            self.regs[reg] = v
        elif reg in (0x08, 0x09):
            self.regs[reg] = self.regs.get(reg, 0) & ~v
        else:
            self.regs[reg] = v


class Board:
    """The nets between the N6 and the shield."""

    def __init__(self, powered=True):
        self.chip = Chip()
        self.powered = powered  # 24 V on the shield
        self.level = {}
        self.max_hz = 25000000  # above this the wires carry nothing
        self.cut_ms = None

    def cut(self):
        """The bus goes off. The N6 keeps running from USB and is not told."""
        self.powered = self.chip.vddio = False
        self.chip.dead = True
        self.cut_ms = time.ticks_ms()

    def hot(self):
        return [n for n in ("P0", "P2", "P3", "P14") if self.level.get(n)]

    def drive(self, name, v):
        old = self.level.get(name, 0)
        self.level[name] = v
        c = self.chip
        if name == "P13":
            if v and self.powered and not c.vddio:
                c.reset()
            c.vddio = bool(v and self.powered)
        if not c.vddio:
            assert not self.hot() or not self.powered, "%s high with the ADIN off" % self.hot()
            if self.cut_ms is not None and not self.hot():
                self.cold_ms, self.cut_ms = time.ticks_diff(time.ticks_ms(), self.cut_ms), None  # how long pins stayed high
        if name == "P14" and v and not old and c.vddio:
            assert self.level.get("P3") == 1, "CS low at the end of reset"
            c.reset()
        if name == "P3":
            c.select(c.vddio and not v)

    def sense(self, name, pull):
        if name == "P6":
            return 1 if self.chip.vddio else 0
        return 0


board = None


class Pin:
    IN, OUT, PULL_DOWN = 0, 1, 2

    def __init__(self, name, mode=0, pull=None, value=None):
        self.name, self.mode, self.pull = name, mode, pull
        if value is not None:
            board.drive(name, value)

    def value(self, v=None):
        if v is None:
            return board.sense(self.name, self.pull) if self.mode == Pin.IN else board.level.get(self.name, 0)
        board.drive(self.name, v)

    def __call__(self, v=None):
        return self.value(v)


class SPI:
    def __init__(self, bus, baudrate, polarity, phase):
        assert (bus, polarity, phase) == (2, 0, 0) and baudrate <= 25000000
        self.baudrate = baudrate

    def write(self, data):
        board.chip.clock(data)

    def write_readinto(self, out, into):
        assert len(out) == len(into)
        into[:] = board.chip.clock(out) if self.baudrate <= board.max_hz else bytes(len(out))


class machine:
    Pin, SPI = Pin, SPI

    @staticmethod
    def unique_id():
        return bytes(range(12))


def install():
    """Put the fakes where n6/lib looks for them. CPython also lacks MicroPython's time functions."""
    import sys
    sys.modules["machine"] = machine
    if not hasattr(time, "ticks_ms"):
        time.ticks_ms = lambda: int(time.monotonic() * 1000)
        time.ticks_diff = lambda a, b: a - b
        time.sleep_ms = lambda ms: time.sleep(ms / 1000)
