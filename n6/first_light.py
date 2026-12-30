"""First test of a shield on an OpenMV N6. From the repo, with the N6 on USB and the shield powered.
The bus must be held on for the whole test, about 4 minutes (README):

    mpremote mount n6/lib run n6/first_light.py

Nothing is written to the N6. Stops at the first failure and switches the ADIN2111 off at the end. Steps:
  1 chip    power, reset, ID, register reads and writes at 1, 12.5 and 25 MHz; goes on at the fastest clean speed
  2 inside  speed through the N6, SPI and chip only: BM2 looped back in the chip. Not a cable test
  3 link    BM1 to its neighbour: link, signal quality, the neighbour's heartbeat
  4 echo    Bristlemouth echo messages to that neighbour and back: speed and loss, comparable to bm/bench.py on the Pi
"""

import sys
import time

import machine

import adin2111 as A
import bcmp
import bench
from shield import Shield

LOOP_PORT, BUS_PORT = 2, 1
READS = 1000
STEP_S, FINAL_S = 5, 60


def say(step, ok, text):
    print("%-6s %-4s %s" % (step, "PASS" if ok else "FAIL", text))
    if not ok:
        raise SystemExit


def chip(sh):
    best = None
    for mhz in (1, 12.5, 25):
        sh.set_speed(mhz)
        wrong = crc = 0
        note = ""
        try:
            a = sh.on()
            for i in range(READS):
                if a.read(A.PHY_ID) != A.PHY_ID_ADIN2111:
                    raise A.AdinError("wrong ID at read %d" % i)  # perhaps no power: don't go on with the pins high
                v = (i * 0x01234567) & 0xFFFFFFFF
                a.write(0x37, v)  # MAC_SCRATCH_0
                wrong += a.read(0x37) != v
            crc = a.crc_errors
            note = "ready in %d ms, %d wrong of %d, %d CRC errors" % (sh.ready_ms, wrong, 2 * READS, crc)
        except A.AdinError as e:
            wrong, note = 1, str(e)
        print("       %s MHz: %s   %s" % (mhz, note, sh.spi))
        if wrong or crc:
            break
        best = mhz
    say("chip", best is not None, "not even 1 MHz is clean" if best is None else "ADIN2111 found, clean up to %s MHz" % best)
    if best < 25:
        print("       25 MHz is not clean: shorten the wires before reading anything into the speeds below")
    sh.set_speed(best)


def inside(sh):
    a = sh.on()
    a.start((LOOP_PORT,))
    a.loopback(LOOP_PORT)
    t = a.wait_link(LOOP_PORT)
    say("inside", t is not None, "BM%d looped inside the chip%s" % (LOOP_PORT, "" if t is None else ", up in %d ms" % t))
    bad = []
    for w in (1, 2, 4):
        r = bench.run(a, LOOP_PORT, bench.LoopFrames(), w, STEP_S)
        print("       " + bench.line(r))
        if not bench.clean(r):
            bad.append(w)
    say("inside", not bad, "%s, %d SPI errors" % ("damaged, or over 1 %% unanswered, with %s in flight" % bad if bad else
                                                  "nothing damaged, under 1 % unanswered", a.spi_errors))


def link(sh, node):
    """-> (driver, neighbour's node ID, heartbeat function)"""
    a = sh.on()
    a.start((BUS_PORT,))
    t = a.wait_link(BUS_PORT, 10000)
    say("link", t is not None, "BM%d %s" % (BUS_PORT, "no link in 10 s: is the neighbour powered?" if t is None else "up in %d ms" % t))
    print("       signal quality %d of 7 (error %d)" % a.sqi(BUS_PORT))
    t0 = checked = time.ticks_ms()
    last = [None]

    def beat():
        now = time.ticks_ms()
        if last[0] is None or time.ticks_diff(now, last[0]) >= 10000:
            last[0] = now
            a.send(BUS_PORT, bcmp.heartbeat(node, now * 1000, BUS_PORT))

    peer = None
    while peer is None and time.ticks_diff(time.ticks_ms(), t0) < 25000:  # Bristlemouth heartbeats come every 10 s
        beat()
        if time.ticks_diff(time.ticks_ms(), checked) >= bench.CHECK_MS:
            checked = time.ticks_ms()
            a.check()
        got = a.recv()
        m = got and bcmp.parse(got[1])
        if m and m[0] == bcmp.HEARTBEAT and bcmp.checksum_ok(got[1]):
            peer = m[1]
    say("link", peer is not None, "neighbour %s" % ("silent for 25 s" if peer is None else "%016x" % peer))
    return a, peer, beat


def echo(a, node, peer, beat):
    best = None
    for size in (64, 512, 1024, 1400):
        for w in (2, 4, 8, 12):
            r = bench.run(a, BUS_PORT, bench.EchoMessages(bcmp, node, peer, size), w, STEP_S, beat)
            print("       " + bench.line(r))
            if bench.clean(r) and (best is None or r["mbps"] > best["mbps"]):
                best = r
    say("echo", best is not None, "no setting lost under 1 %" if best is None else "best: " + bench.line(best))
    r = bench.run(a, BUS_PORT, bench.EchoMessages(bcmp, node, peer, best["size"]), best["window"], FINAL_S, beat)
    print("       one minute: " + bench.line(r))
    c = a.counters(BUS_PORT)
    errors = {k: c[k] for k in ("rx_crc", "rx_align", "rx_length", "rx_phy", "rx_ifg", "rx_full")}
    say("echo", bench.clean(r), "over that minute. For information, not judged: chip's error counters %s, %d SPI errors" % (errors, a.spi_errors))


def main():
    node = bcmp.node_id(machine.unique_id())
    print("N6 node %016x, %s" % (node, sys.version))
    sh = Shield()
    try:
        chip(sh)
        inside(sh)
        echo_args = link(sh, node)
        echo(echo_args[0], node, echo_args[1], echo_args[2])
        print("ALL PASSED")
    finally:
        sh.off()


main()
