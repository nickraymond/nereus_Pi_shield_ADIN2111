"""Stage 6: BM bus link to a Spotter (bus supply and host; Nick, 2026-12-20).

The Spotter feeds DUT J9 (BM2) in place of the bench supply, so this stage runs on its own after a
power-off and rewire (`--from 6 --to 6`), and a repeat run without a Spotter passes `--skip 6`. This stage proves the 10BASE-T1L link and that Bristlemouth frames from
the Spotter arrive (IPv6, BCMP = IP protocol 0xBC). Sending BCMP from the Pi is bm/ (Sofar's bm_sbc over the
ADIN netdevs); it is not wired into this stage yet, so that step is recorded as skipped.
"""

from . import net
from .common import prepare

ID = "6"
NAME = "BM bus link to a Spotter"
CAPTURE_S = 60


def run(ctx):
    prepare(ctx)
    sh = ctx.hw.sh
    ifn = net.ifname(ctx, net.PORT2)
    net.up(ctx, ifn)
    ctx.ask("S6_spotter_connected", "Confirm the wiring made before power-on: the Spotter's BM cable "
            "(polarity checked) feeds DUT J9, the bench supply is disconnected", "action")
    t = net.wait_carrier(ctx, ifn, 30)
    ctx.measure("S6_link_s", t, "s", note=ifn)
    if t is None:
        return
    try:
        own_mac = sh.read("/sys/class/net/%s/address" % ifn)
    except OSError:
        own_mac = None
    filt = "ip6 and not ether src %s" % own_mac if own_mac else "ip6"
    # -Q in: received frames only, so the Pi's own router solicitations / MLD / DAD can't count
    _, out = ctx.run_watched("timeout %d tcpdump -Q in -n -l -i %s '%s' 2>/dev/null" % (CAPTURE_S, ifn, filt),
                             timeout=CAPTURE_S + 15)
    ctx.log.artifact("s6_tcpdump.txt", out)
    lines = [l for l in out.splitlines() if "IP6" in l]
    bcmp = [l for l in lines if "ip-proto-188" in l or "proto 188" in l]
    ctx.measure("S6_bm_frames", len(lines), "count")
    ctx.record("S6_bcmp_frames", len(bcmp), "count", note="IPv6 next header 0xBC (BCMP)")
    _, st = sh.run("ip -s link show dev %s" % ifn)
    ctx.measure("S6_rx_errors", net.parse_link_errors(st), "count")
    _, eth = sh.run("ethtool %s" % ifn)
    ctx.record("S6_sqi", net.parse_sqi(eth), "/7")
    v, a = ctx.avg_power(2.0)
    ctx.record("S6_vbus_v", v, "V", note="bus voltage from the Spotter at the DUT")
    ctx.record("S6_current_ma", a * 1000, "mA")
    ctx.record("S6_bcmp_heartbeat", "skipped", note="send side not in this stage yet: run bm/ (bm_sbc_multinode --adin) by hand")
