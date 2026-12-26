"""Stage 7: Ethernet on a short wire, against NS-REF (a passing shield on a second Pi Zero 2 W).

Two setups so the DUT's INA232 stays in the power path (power enters at J9). One setup per run
(`--setup a|b`), because moving from a to b cuts the DUT Pi's power:
  a: bench supply -> DUT J9; DUT J10 -> cable -> NS-REF J9   (tests DUT port 1 and the pass-through;
     NS-REF may be hot-plugged, it boots from the DUT's bus; bench limit 600 mA)
  b: bench supply -> NS-REF J9; NS-REF J10 -> cable -> DUT J9 (tests DUT port 2; wired before power-on)
Order on the bench: 7a, 8a (swap the cable for the spool at DUT J10; NS-REF reboots), power off,
rewire b, 7b, power off, spool, 8b.
Per setup: link time, 1000 pings over IPv6 link-local, iperf3 TCP both ways 60 s, UDP 8 Mbit/s, link
errors, SQI. Stage 8 is the same with the 30 m spool (s8_ethernet30.py).
Stage 7 also turns on the port LED (pin mux + LED_CNTRL, hw/mii.py) and asks the operator whether the DUT's LED for the
tested port blinked during the traffic (Nick 2026-12-22, DoD doc; `--no-led` leaves the question out).
"""

from . import net
from .common import prepare
from ..hw import mii

ID = "7"
PER_SETUP = True  # status saved as 7a / 7b (QE PR #42 #2)
NAME = "Ethernet, short wire"
CABLE = "short BM cable (<= 0.5 m)"
PREFIX = "S7"
IPERF_S = 60

SETUPS = {
    "a": (net.PORT1, "Connect NS-REF: DUT J10 -> {cable} -> NS-REF J9 (hot plug is fine; NS-REF boots "
                     "from the DUT's bus). Bench limit 600 mA"),
    "b": (net.PORT2, "Confirm the wiring made before power-on: bench supply -> NS-REF J9; NS-REF J10 -> "
                     "{cable} -> DUT J9"),
}
PEER_BOOT_S = 150
LEDS = {net.PORT1: "BM1 (D9, east)", net.PORT2: "BM2 (D10, west)"}  # DESIGN D40


def connect(ctx, cable, prefix):
    """Wiring prompt, NS-REF reachable, link up, NS-REF's link-local address.
    -> (key prefix, port, local ifname, iperf target) or None after a failed check."""
    name = ctx.opts.get("setup", "a")
    if name not in SETUPS:
        raise ValueError("--setup must be a or b, got %r" % name)
    port, wiring = SETUPS[name]
    p = "%s%s_" % (prefix, name)
    ctx.ask(p + "wired", "Setup %s: %s" % (name, wiring.format(cable=cable)), "action")
    t_peer = ctx.now()
    while net.peer_run(ctx, "true", timeout=20)[0] != 0:
        if ctx.now() - t_peer > PEER_BOOT_S:
            ctx.check(p + "peer_reachable", False, "no SSH to %s within %d s" % (ctx.opts.get("peer"), PEER_BOOT_S))
            return
        ctx.sleep(5)
    ctx.check(p + "peer_reachable", True, "SSH to %s" % ctx.opts.get("peer"))
    ifn = net.ifname(ctx, port)
    net.up(ctx, ifn)
    net.peer_run(ctx, "for d in /sys/bus/spi/devices/spi0.0/net/*; do n=$(basename $d); "
                      "sudo sysctl -qw net.ipv6.conf.$n.disable_ipv6=0; sudo ip link set $n up; done")
    t = net.wait_carrier(ctx, ifn, 30)
    ctx.measure(p + "link_s", t, "s", note="%s (%s)" % (ifn, port))
    if t is None:
        return
    _, pif = net.peer_run(ctx, net.PEER_LINKED_IF)
    pif = pif.strip().splitlines()[0] if pif.strip() else None
    ctx.check(p + "peer_linked", pif is not None, "NS-REF interface with carrier: %s" % pif)
    if pif is None:
        return
    _, a = net.peer_run(ctx, "ip -6 -o addr show dev %s scope link" % pif)
    addr = net.link_local(a)
    ctx.check(p + "peer_addr", addr is not None, "NS-REF %s link-local %s" % (pif, addr))
    if addr is None:
        return
    return p, port, ifn, "%s%%%s" % (addr, ifn)


def run(ctx, cable=CABLE, prefix=PREFIX):
    prepare(ctx)
    sh = ctx.hw.sh
    got = connect(ctx, cable, prefix)
    if got is None:
        return
    p, port, ifn, target = got
    led = prefix == "S7" and ctx.hw.mii is not None and not ctx.opts.get("no_led")
    if led:
        try:  # a failure here fails the LED check only; ping and iperf still run (QE PR #42 #3)
            regs = mii.led1_on(ctx.hw.mii, ifn)
        except OSError as e:
            ctx.check(p + "led1_setup", False, "%s: %s" % (ifn, e))
            led = False
        else:
            for name, (b, a) in sorted(regs.items()):
                ctx.record(p + name.lower(), "0x%04X -> 0x%04X" % (b, a), note="PHY MMD 0x1E, %s" % ifn)
            led = ctx.check(p + "led1_setup", mii.led1_ready(regs),
                            "LED_1 routed (DIGIO_PINMUX 3:1 = 0), LED1_EN, function link + activity")
    other = LEDS[net.PORT2 if port == net.PORT1 else net.PORT1]
    if led and not ctx.opts.get("fitted"):
        ctx.ask(p + "led_watch", "Watch the DUT's %s and %s LEDs for the next ~3 minutes of traffic"
                % (LEDS[port], other), "action")

    _, out = ctx.run_watched("ping -6 -c 1000 -i 0.01 -q %s" % target, timeout=60)
    loss, rtt = net.parse_ping(out)
    ctx.measure(p + "ping_loss_pct", loss, "%")
    ctx.record(p + "ping_rtt_ms", rtt, "ms")

    net.peer_run(ctx, "pkill -x iperf3; iperf3 -s -D")
    ctx.sleep(1.0)
    _, tx = ctx.run_watched("iperf3 -J -t %d -c %s" % (IPERF_S, target), timeout=IPERF_S + 30)
    _, rx = ctx.run_watched("iperf3 -J -R -t %d -c %s" % (IPERF_S, target), timeout=IPERF_S + 30)
    _, udp = ctx.run_watched("iperf3 -J -u -b 8M -t 20 -c %s" % target, timeout=60)
    net.peer_run(ctx, "pkill -x iperf3")
    if led:  # own port's LED blinks, the other port's stays dark (no traffic there)
        ctx.look(p + "led_blinked", "Did the DUT's %s LED blink during the traffic while %s stayed dark?"
                 % (LEDS[port], other))
    ctx.log.artifact("%s_iperf_tx.json" % p.rstrip("_"), tx)
    ctx.log.artifact("%s_iperf_rx.json" % p.rstrip("_"), rx)
    ctx.log.artifact("%s_iperf_udp.json" % p.rstrip("_"), udp)
    jt, jr, ju = net.iperf_json(tx), net.iperf_json(rx), net.iperf_json(udp)
    ctx.measure(p + "tcp_tx_mbps", _mbps(jt, "sum_received"), "Mbit/s")
    ctx.measure(p + "tcp_rx_mbps", _mbps(jr, "sum_received"), "Mbit/s")
    ctx.record(p + "tcp_retransmits", jt.get("end", {}).get("sum_sent", {}).get("retransmits"))
    ctx.measure(p + "udp_loss_pct", ju.get("end", {}).get("sum", {}).get("lost_percent"), "%")

    _, st = sh.run("ip -s link show dev %s" % ifn)
    ctx.measure(p + "link_errors", net.parse_link_errors(st), "count")
    _, eth = sh.run("ethtool %s" % ifn)
    ctx.record(p + "sqi", net.parse_sqi(eth), "/7")
    v, a = ctx.avg_power(2.0)
    ctx.record(p + "vbus_v", v, "V")
    ctx.record(p + "current_ma", a * 1000, "mA")


def _mbps(j, which):
    bps = j.get("end", {}).get(which, {}).get("bits_per_second")
    return bps / 1e6 if bps is not None else None
