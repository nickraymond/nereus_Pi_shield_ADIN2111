"""Helpers for the network stages: local and peer (NS-REF host over SSH) commands, link waits, parsers."""

import json
import os
import re
import shlex

from ..hw import kdriver, mii

PORT1, PORT2 = "p0", "p1"  # adin1110.c phys_port_name "p%d", nr 0 = port 1 (J10 / BM1)


def ifname(ctx, port):
    devs = kdriver.netdevs(ctx.hw.sh)
    if port not in devs:
        raise RuntimeError("no netdev for %s (have %s): is the adin1110 driver bound? run stage 1" % (port, devs))
    return devs[port]


def up(ctx, ifn):
    """Link up with kernel IPv6 on: stages 7-8 ping and iperf over link-local. bm/adin_ifaces.sh turns it off
    for Bristlemouth, so turn it back on here (QE S12 #11)."""
    ctx.hw.sh.run("sysctl -qw net.ipv6.conf.%s.disable_ipv6=0" % ifn)
    ctx.hw.sh.run("ip link set %s up" % ifn)
    port_led(ctx, ifn)


def port_led(ctx, ifn):
    """Port LED (D9 on BM1, D10 on BM2) on by default: lit with a link, blinking with traffic (Nick 2026-12-29). The chip
    forgets it at every reset, so each stage that brings a port up sets it. Best effort: only stage 7 checks it."""
    if ctx.hw.mii is None:
        return
    regs = {}
    try:
        regs = mii.led1_on(ctx.hw.mii, ifn)
        ok, err = mii.led1_ready(regs), ""
    except OSError as e:
        ok, err = False, str(e)
    if not ok:
        ctx.out("  %s: port LED not set (%s); a dark LED doesn't mean no link" % (ifn, err or "read-back differs"))
    ctx.log.event(stage=ctx.stage, event="port_led", ifname=ifn, on=ok, error=err,
                  **{k.lower(): "0x%04X -> 0x%04X" % v for k, v in regs.items()})


def wait_carrier(ctx, ifn, timeout):
    t0 = ctx.now()
    while ctx.now() - t0 < timeout:
        if kdriver.carrier(ctx.hw.sh, ifn):
            return ctx.now() - t0
        ctx.sleep(0.1)
    return None


def peer_run(ctx, cmd, timeout=120):
    peer = ctx.opts.get("peer")
    if not peer:
        raise RuntimeError("this stage needs --peer user@host (the NS-REF Pi)")
    ssh = "ssh -o BatchMode=yes -o ConnectTimeout=10 %s %s" % (peer, shlex.quote(cmd))
    user = os.environ.get("SUDO_USER")
    if user and not ctx.opts.get("sim"):
        ssh = "sudo -u %s %s" % (user, ssh)  # the runner runs as root; SSH keys belong to the user
    return ctx.hw.sh.run(ssh, timeout=timeout)


PEER_LINKED_IF = ("for d in /sys/bus/spi/devices/spi0.0/net/*; do "
                  "[ \"$(cat $d/carrier 2>/dev/null)\" = 1 ] && basename $d; done")


def link_local(out):
    m = re.search(r"inet6 (fe80::[0-9a-f:]+)/64", out)
    return m.group(1) if m else None


def parse_ping(out):
    m = re.search(r"(\d+) packets transmitted, (\d+) received", out)
    if not m:
        return None, None
    sent, recv = int(m.group(1)), int(m.group(2))
    rtt = re.search(r"= [\d.]+/([\d.]+)/", out)
    return (100.0 * (sent - recv) / sent if sent else 100.0), (float(rtt.group(1)) if rtt else None)


def parse_link_errors(out):
    """Sum of RX and TX errors from `ip -s link show dev X`."""
    nums = re.findall(r"^\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", out, re.M)
    return sum(int(n[2]) for n in nums[:2]) if nums else None


def parse_sqi(out):
    m = re.search(r"SQI:\s*(\d+)", out)
    return int(m.group(1)) if m else None


def iperf_json(out):
    start = out.find("{")
    return json.loads(out[start:]) if start >= 0 else {}
