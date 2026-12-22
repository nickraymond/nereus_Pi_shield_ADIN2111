"""Stage 6: BM bus link to a Spotter (bus supply and host; Nick, 2026-12-20).

The Spotter feeds the DUT in place of the bench supply, so this stage runs on its own after a power-off and
rewire (`--from 6 --to 6`), and a repeat run without a Spotter passes `--skip 6`. Both BM ports are tested,
one per run (`--setup`, Nick 2026-12-22, DoD doc):
  a: Spotter -> DUT J9 (BM2, ADIN port 2); the INA232 is in the power path
  b: Spotter -> DUT J10 (BM1, ADIN port 1); the INA232 shunt is on J9 only, so it reads ~0 here
Keys carry the setup (S6a_, S6b_) and share the S6_ limits. This stage proves the 10BASE-T1L link and that Bristlemouth frames from
the Spotter arrive (IPv6, BCMP = IP protocol 0xBC). Sending BCMP from the Pi is bm/ (Sofar's bm_sbc over the
ADIN netdevs); it is not wired into this stage yet, so that step is recorded as skipped.
"""

from . import net
from .common import prepare

ID = "6"
PER_SETUP = True  # status saved as 6a / 6b (QE PR #42 #2)
NAME = "BM bus link to a Spotter"
CAPTURE_S = 60
SETUPS = {"a": (net.PORT2, "J9 (BM2)"), "b": (net.PORT1, "J10 (BM1)")}


def run(ctx):
    prepare(ctx)
    sh = ctx.hw.sh
    name = ctx.opts.get("setup", "a")
    if name not in SETUPS:
        raise ValueError("--setup must be a or b, got %r" % name)
    port, conn = SETUPS[name]
    p = "S6%s_" % name
    ifn = net.ifname(ctx, port)
    net.up(ctx, ifn)
    ctx.ask(p + "spotter_connected", "Setup %s: confirm the wiring made before power-on: the Spotter's BM cable "
            "(polarity checked) feeds DUT %s, the bench supply is disconnected%s" % (
                name, conn, "" if name == "a" else ". The INA232 can't see this port's current: no "
                "over-current stop in this setup"), "action")
    t = net.wait_carrier(ctx, ifn, 30)
    ctx.measure(p + "link_s", t, "s", note="%s (%s)" % (ifn, conn))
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
    ctx.log.artifact("s6%s_tcpdump.txt" % name, out)
    lines = [l for l in out.splitlines() if "IP6" in l]
    bcmp = [l for l in lines if "ip-proto-188" in l or "proto 188" in l]
    ctx.measure(p + "bm_frames", len(lines), "count")
    ctx.record(p + "bcmp_frames", len(bcmp), "count", note="IPv6 next header 0xBC (BCMP)")
    _, st = sh.run("ip -s link show dev %s" % ifn)
    ctx.measure(p + "rx_errors", net.parse_link_errors(st), "count")
    _, eth = sh.run("ethtool %s" % ifn)
    ctx.record(p + "sqi", net.parse_sqi(eth), "/7")
    v, a = ctx.avg_power(2.0)
    ctx.record(p + "vbus_v", v, "V", note="bus voltage from the Spotter at the DUT")
    ctx.record(p + "current_ma", a * 1000, "mA", note="" if name == "a" else "~0: shunt is on J9 only")
    ctx.record(p + "bcmp_heartbeat", "skipped", note="send side not in this stage yet: run bm/ (bm_sbc_multinode --adin) by hand")
