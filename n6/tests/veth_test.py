"""first_light.py against Sofar's own Bristlemouth stack: the simulated chip's BM1 cable is a virtual Linux link, with
bm_sbc (built by bm/build.sh) at the other end. Shows that a real Bristlemouth node accepts and answers our messages.

    sudo python3 n6/tests/veth_test.py [work-dir of bm/build.sh, default /tmp/bm_sbc_build]

Needs root (virtual link, raw sockets) and iproute2. No hardware.
"""

import os
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "../lib")]

import sim

sim.install()
PEER = 0x0000000000000B02


class Cable:
    def __init__(self, ifname):
        self.s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x86DD))
        self.s.bind((ifname, 0x86DD))
        self.s.setblocking(False)

    def send(self, f):
        self.s.send(f)
        return []

    def poll(self, chip):
        while len(chip.rx[0]) < 4:
            try:
                f, a = self.s.recvfrom(2048)
            except BlockingIOError:
                return
            if a[2] != 4:  # PACKET_OUTGOING: our own
                chip.arrive(0, f)


def main():
    work = sys.argv[1] if len(sys.argv) > 1 else "/tmp/bm_sbc_build"
    binary = os.path.join(work, "bm_sbc/build/all/bm_sbc_multinode")
    tmp = tempfile.mkdtemp(prefix="n6_veth_")
    subprocess.check_call("ip link add n6a type veth peer name n6b", shell=True)
    node = None
    try:
        for i in ("n6a", "n6b"):
            f = "/proc/sys/net/ipv6/conf/%s/disable_ipv6" % i
            if os.path.exists(f):
                with open(f, "w") as h:
                    h.write("1")
            subprocess.check_call(["ip", "link", "set", i, "up"])
        log = open(os.path.join(tmp, "bm_sbc.log"), "w")
        node = subprocess.Popen([binary, "--node-id", "0x%016x" % PEER, "--adin", "n6b", "--log-stdout", "--log-dir", tmp,
                                 "--socket-dir", tmp, "--cfg-dir", tmp], stdout=log, stderr=log)
        time.sleep(2)
        if node.poll() is not None:
            sys.exit("bm_sbc stopped: " + open(log.name).read())
        cable = Cable("n6a")
        chip = sim.Chip
        plain = chip.value
        chip.value = lambda self, reg: (cable.poll(self) if reg == 0x09 else None, plain(self, reg))[1]
        sim.board = sim.Board()
        sim.board.chip.neighbour = cable.send
        out = []

        def show(*a):
            out.append(" ".join(str(x) for x in a))
            print(out[-1])

        with open(os.path.join(HERE, "../first_light.py")) as f:
            src = f.read().replace("STEP_S, FINAL_S = 5, 60", "STEP_S, FINAL_S = 0.3, 3").replace("READS = 1000", "READS = 20")
        exec(src, {"__name__": "first_light", "print": show})
        import bcmp
        me = "%016x" % bcmp.node_id(bytes(range(12)))
        log.flush()
        heard = me in open(log.name).read()
        print("%s Sofar's node lists us (%s) as a neighbour" % ("PASS" if heard else "FAIL", me))
        ok = heard and out[-1] == "ALL PASSED" and any("%016x" % PEER in x for x in out)
        print("logs: " + tmp)
        sys.exit(0 if ok else 1)
    finally:
        if node:
            node.kill()
        subprocess.call(["ip", "link", "del", "n6a"])


main()
