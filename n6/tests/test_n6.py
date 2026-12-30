"""n6/lib against the simulated chip. Run from the repo with either Python:

    python3 n6/tests/test_n6.py
    micropython n6/tests/test_n6.py
"""

import struct
import sys

HERE = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
sys.path[:0] = [HERE, HERE + "/../lib"]

import sim

sim.install()

import adin2111 as A
import bcmp
import bench
import shield

PEER = 0xC3C564B91856226C


def fresh(**kw):
    sim.board = sim.Board(**kw)
    return shield.Shield(25)


def raises(kind, fn, *args):
    try:
        fn(*args)
    except kind as e:
        return str(e)
    raise AssertionError("%s not raised" % kind)


def frame(n, fill=0xAA):
    return bytes([2, 0, 0, 0, 0, 1, 2, 0, 0, 0, 0, 2, 0x88, 0xB5]) + bytes([fill]) * (n - 14)


def test_crc8():
    assert A.crc8(b"123456789") == 0xF4  # the standard check value for this polynomial


def test_power_order():
    sh = fresh()
    a = sh.on()
    assert a.read(A.PHY_ID) == A.PHY_ID_ADIN2111
    sh.off()
    assert not any(sim.board.level.get(p) for p in ("P0", "P2", "P3", "P13", "P14"))
    sh.on()


def test_no_shield_power():
    sh = fresh(powered=False)
    assert "no power" in raises(OSError, sh.on)
    assert not any(sim.board.level.values()), "a pin was left high"


def test_wrong_chip():
    sh = fresh()
    old, sim.Chip.ID = sim.Chip.ID, 0x0283BC91
    try:
        sim.board = sim.Board()
        assert "0x0283BC91" in raises(A.AdinError, sh.on)
    finally:
        sim.Chip.ID = old


def test_register_crc():
    a = fresh().on()
    sim.board.chip.flip_reads = 1
    assert a.read(A.PHY_ID) == A.PHY_ID_ADIN2111 and a.crc_errors == 1  # one bad read is repeated
    sim.board.chip.flip_reads = 2
    raises(A.AdinError, a.read, A.PHY_ID)


def test_start():
    a = fresh().on()
    a.start((1, 2))
    c = sim.board.chip
    assert c.regs[0x3E] == 0x02204042 and c.regs[0x04] & 0x8000
    assert c.regs[0x0D] == ~(1 << 4 | 1 << 17 | 1 << 10) & 0xFFFFFFFF
    for p in (0, 1):
        assert c.phy[p][(0x1E, 0x8812)] == 0 and c.phy[p][(7, 0x204)] & 0x3000 == 0
        assert c.phy[p][(0x1E, 0x8C56)] == 0xF0 and c.phy[p][(0x1E, 0x8C82)] == 0x8080  # as read on board 0037
    assert a.link(1) and not a.link(2)
    assert a.sqi(1) == (7, 0x20)
    a = fresh().on()
    a.start((1,))
    assert sim.board.chip.phy[1][(0x1E, 0x8812)] == 1


def test_frame_sizes():
    a = fresh().on()
    a.start((2,))
    a.loopback(2)
    assert a.wait_link(2) is not None
    for n in list(range(14, 80)) + [1511, 1512, 1513, 1514, 1518]:
        f = frame(n, n & 0xFF)
        assert a.send(2, f)
        port, got = a.recv()
        assert port == 2 and bytes(got) == f + bytes(max(60 - n, 0)), n
        assert a.recv() is None
    raises(ValueError, a.send, 2, frame(1519))
    # a long frame first, then a short one: nothing of the long one may leak into the padding
    a.send(2, frame(1514, 0xFF))
    a.recv()
    a.send(2, frame(20))
    assert bytes(a.recv()[1][20:]) == bytes(40)


def test_transmit_space():
    a = fresh().on()
    a.start((2,))
    c = sim.board.chip
    c.regs[0x32] = 1518 // 2 - 1  # one half-word short of a 1514-byte frame + 2 + 2
    assert a.send(2, frame(1514)) is False and c.regs.get(0xD8) is None
    c.regs[0x32] += 1
    assert a.send(2, frame(1514)) is True and c.regs[0xD8] == 1


def test_loop_speed():
    a = fresh().on()
    a.start((2,))
    a.loopback(2)
    r = bench.run(a, 2, bench.LoopFrames(), 4, 0.3)
    assert r["ok"] == r["sent"] > 10 and not (r["lost"] or r["damaged"] or r["late"] or r["other"]), r
    sim.board.chip.drop_every = 10
    r = bench.run(a, 2, bench.LoopFrames(), 4, 0.2, None, 20)
    assert r["ok"] + r["lost"] == r["sent"] and r["lost"] == r["chip_full"] > 0, r


def node(f, seen=[]):
    """A Bristlemouth node written separately from bcmp.py: checks what it hears, answers echo requests."""
    size = struct.unpack(">H", f[18:20])[0]
    body = f[54:54 + size]
    words = f[22:54] + struct.pack(">II", size, 0xBC) + body
    words += bytes(len(words) & 1)
    s = sum(struct.unpack(">%dH" % (len(words) // 2), words))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    assert s == 0xFFFF, "bad checksum"
    kind = struct.unpack("<H", body[:2])[0]
    me = struct.pack(">Q", PEER)
    if kind == 1:
        assert f[:6] == b"\x33\x33\0\0\0\x01" and f[38:40] == b"\xff\x02" and f[24] == 1
        reply = b"\x01\0" + bytes(11) + struct.pack("<QI", 123456, 10)
        dst = f[38:54]
    else:
        assert kind == 2 and f[38:40] == b"\xff\x03" and f[24] == 0 and body[13:21] == struct.pack("<Q", PEER)
        reply = b"\x03\0" + bytes(11) + struct.pack("<Q", PEER) + body[21:]
        dst = f[38:54]
    src = b"\xfe\x80" + bytes(6) + me
    words = src + dst + struct.pack(">II", len(reply), 0xBC) + reply
    words += bytes(len(words) & 1)
    s = sum(struct.unpack(">%dH" % (len(words) // 2), words))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    reply = reply[:2] + struct.pack(">H", ~s & 0xFFFF) + reply[4:]
    return [b"\x33\x33\0\0\0\x01\x02\0\0\0\0\x09\x86\xdd" + b"\x60\0\0\0" + struct.pack(">HBB", len(reply), 0xBC, 64) + src + dst + reply]


def test_echo():
    a = fresh().on()
    a.start((1,))
    sim.board.chip.neighbour = node
    a.send(1, bcmp.heartbeat(7, 5000000000, 1))
    kind, who, _ = bcmp.parse(a.recv()[1])
    assert (kind, who) == (bcmp.HEARTBEAT, PEER)
    for size in (1, 64, 1400):
        t = bench.EchoMessages(bcmp, 0x1122334455667788, PEER, size)
        for seq in (0, 1, 0xFF, 0x100, 0xABCD, 0xFFFF):  # the checksum is adjusted, not recomputed: node() checks it
            a.send(1, t.request(seq))
            f = a.recv()[1]
            assert bcmp.checksum_ok(f) and t.match(f) == (seq, True)
            bad = bytearray(f)
            bad[81] ^= 1
            assert t.match(memoryview(bad)) == (seq, False)
    r = bench.run(a, 1, bench.EchoMessages(bcmp, 5, PEER, 1400), 8, 0.3)
    assert r["ok"] == r["sent"] > 5, r


def first_light(neighbour=node, final="0.1", **chip):
    """The whole script on a simulated board. -> what it printed, and how it ended. It must always leave the shield off."""
    out = []
    end = None
    sim.board.chip.neighbour = neighbour
    for k, v in chip.items():
        setattr(sim.board.chip, k, v)
    with open(HERE + "/../first_light.py") as f:
        src = f.read().replace("STEP_S, FINAL_S = 5, 60", "STEP_S, FINAL_S = 0.05, " + final).replace("READS = 1000", "READS = 20")
    try:
        exec(src, {"__name__": "first_light", "print": lambda *a: out.append(" ".join(str(x) for x in a))})
    except (SystemExit, A.AdinError, OSError) as e:
        end = e
    assert not any(sim.board.level.get(p) for p in ("P0", "P2", "P3", "P13", "P14")), "a pin was left high"
    if "-v" in sys.argv:
        print("\n".join(out), repr(end))
    return out, end


def test_first_light():
    sim.board = sim.Board()
    out, end = first_light()
    assert end is None and out[-1] == "ALL PASSED", "\n".join(out)


def test_first_light_half_lost():
    sim.board = sim.Board()
    out, end = first_light(drop_every=2)
    assert isinstance(end, SystemExit) and out[-1].startswith("inside FAIL"), "\n".join(out)


def test_first_light_slow_wires():
    sim.board = sim.Board()
    sim.board.max_hz = 1000000
    out, end = first_light()
    assert end is None and out[-1] == "ALL PASSED" and "clean up to 1 MHz" in "\n".join(out), "\n".join(out)
    sim.board = sim.Board()
    sim.board.max_hz = 0
    out, end = first_light()
    assert isinstance(end, SystemExit) and out[-1].startswith("chip   FAIL"), "\n".join(out)


def lost_power(out, end):
    assert isinstance(end, A.AdinError) and "lost power" in str(end), (end, out)
    assert "ALL PASSED" not in out
    assert sim.board.cold_ms < 500, "pins high into a dead chip for %d ms" % sim.board.cold_ms


def test_bus_off_waiting_for_neighbour():
    sim.board = sim.Board()

    def silent(f):
        sim.board.cut()
        return []

    lost_power(*first_light(silent))


def test_bus_off_in_last_step():
    sim.board = sim.Board()
    sent = [0, None]

    def cutting(f):
        # 1400-byte messages come last of all sizes; the 16 runs before the last take 0.05 s each
        sent[0] += 1
        if sent[1] is None:
            sent[1] = sim.time.ticks_ms()
        if sim.board.powered and sim.time.ticks_diff(sim.time.ticks_ms(), sent[1]) > 1500:
            sim.board.cut()
        return node(f)

    out, end = first_light(cutting, "3")
    assert any(x.startswith("echo   PASS best") for x in out), "\n".join(out)
    lost_power(out, end)


def test_bus_off_at_the_very_end():
    """Too late for the check inside the loop: the one after it must catch it. Likewise a dip that only resets the chip."""
    for what in ("cut", "dip"):
        a = fresh().on()
        a.start((1,))
        sim.board.chip.neighbour = node
        t = bench.EchoMessages(bcmp, 5, PEER, 64)
        plain, a.check = a.check, lambda: None
        bench.run(a, 1, t, 2, 0.05)
        a.check = plain
        if what == "cut":
            sim.board.cut()
        else:
            sim.board.chip.reset()
            sim.board.chip.ready_reads = 0
        assert "lost power" in raises(A.AdinError, bench.run, a, 1, t, 2, 0)


if __name__ == "__main__":
    tests = sorted(k for k in globals() if k.startswith("test_"))
    for t in tests:
        globals()[t]()
        print("ok", t)
    print("%d tests passed on %s" % (len(tests), sys.implementation.name))
