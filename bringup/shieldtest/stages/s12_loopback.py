"""Stage 12: speed between the Pi and the ADIN2111, looped back inside the chip. No cable, nobody at the bench.

Each port's PHY is put in PCS loopback (MMD 3, 0x08E6 bit 14, AN-2553): what the MAC sends comes straight back and
nothing reaches the connector. So this measures Pi + SPI + MAC + the digital half of the PHY. It says nothing about
the transformer, connector or cable: stages 7, 8 and 11 do that. A port without its transformer can run it too.

Per port, 1514-byte frames:
  one way   frames addressed to nobody: the chip drops them on return, SPI carries transmit traffic only
  echo      frames addressed to the port itself: SPI carries every frame twice. Offered rate stepped down until
            at most 0.1 % is lost
Then both ports at once, which loads the shared SPI bus and the driver's shared transmit space: flat out, where the
split between the ports is recorded (on board 0037 p0 took nearly all of it), then the highest rate that BOTH ports
sustain, every port judged on its own.
Rates are Ethernet frame bits (header included, FCS not); a 10 Mbit/s line carries at most 9.84 of them.
"""

from ..hw import kdriver, mii
from ..hw.linux import HwError
from . import net
from .common import prepare

ID = "12"
NAME = "SPI and ADIN speed, looped inside the chip (not a cable test)"

MMD_PCS, PCS_10T1L_CTRL, PCS_LOOPBACK = 3, 0x08E6, 1 << 14  # Linux uapi/mdio.h MDIO_PCS_10T1L_CTRL; AN-2553
MMD_PMA, BT1_CONTROL, BT1_TYPE_MASK, BT1_TYPE_10T1L = 1, 0x0834, 0x000F, 2  # ADIN2111 Rev. B, PMA_PMD_BT1_CONTROL
RUN_S = 10
LENGTH = 1514
LOSS_PCT = 0.1
SUSTAIN = 0.95  # both ports at once: each must carry this share of the rate offered to it
RATES = [None, 9.0, 8.0, 7.0, 6.0, 5.0, 4.0, 3.0, 2.0, 1.0]  # None = as fast as it goes


def set_loopback(ctx, ifn, on):
    m = ctx.hw.mii
    phy = m.phy_addr(ifn)
    v = mii.mmd_read_stable(m, ifn, phy, MMD_PCS, PCS_10T1L_CTRL)
    return mii.mmd_set(m, ifn, phy, MMD_PCS, PCS_10T1L_CTRL, v | PCS_LOOPBACK if on else v & ~PCS_LOOPBACK)


def set_type_10t1l(ctx, ifn):
    """Forced mode through ethtool clears BT1_TYPE_SEL (reset value 2 = 10BASE-T1L) to 0 = 100BASE-T1, which this PHY
    does not have, so no link ever comes up (board 0037, kernel 6.18.65). Put the type back; autonegotiation ignores it."""
    m = ctx.hw.mii
    phy = m.phy_addr(ifn)
    v = mii.mmd_read_stable(m, ifn, phy, MMD_PMA, BT1_CONTROL)
    return mii.mmd_set(m, ifn, phy, MMD_PMA, BT1_CONTROL, (v & ~BT1_TYPE_MASK) | BT1_TYPE_10T1L)


def enter(ctx, ifn):
    """Forced link settings (AN-2553: autonegotiation off for a loopback), then the loopback bit."""
    sh = ctx.hw.sh
    sh.run("sysctl -qw net.ipv6.conf.%s.disable_ipv6=1" % ifn)  # nothing but our frames on the port
    sh.run("ip link set %s up" % ifn, check=True)
    ctx.sleep(0.5)
    sh.run("ethtool -s %s autoneg off speed 10 duplex full master-slave forced-master" % ifn, check=True)
    set_type_10t1l(ctx, ifn)
    set_loopback(ctx, ifn, True)
    net.port_led(ctx, ifn)
    return net.wait_carrier(ctx, ifn, 10)


def leave(ctx):
    """Unbind and bind the driver: it resets the chip, so loopback, forced mode and the sysctl all go back to boot state."""
    sh = ctx.hw.sh
    kdriver.to_spidev(sh)
    devs = kdriver.to_kernel(sh)
    left = []
    for ifn in sorted(devs.values()):
        sh.run("ip link set %s up" % ifn, check=True)  # PHY registers are only reachable with the interface up
        if mii.mmd_read_stable(ctx.hw.mii, ifn, ctx.hw.mii.phy_addr(ifn), MMD_PCS, PCS_10T1L_CTRL) & PCS_LOOPBACK:
            left.append(ifn)
    return left


def load(ctx, ifns, echo, mbps=None):
    """Run the load on every port in `ifns` at once -> list of results, one per port."""
    runs = []
    try:
        for ifn in ifns:
            runs.append(ctx.hw.ethloop.start(ifn, LENGTH, echo, mbps))
        ctx.sleep(RUN_S)  # the watched sleep: the INA232 ceiling holds during the load
    finally:
        res = [r.stop() for r in runs]
    for ifn, r in zip(ifns, res):
        ctx.log.event(stage=ctx.stage, event="loop_load", ifname=ifn, echo=echo, offered_mbps=mbps, **r)
        if r["error"]:
            raise RuntimeError("frame load on %s stopped: %s" % (ifn, r["error"]))
    return res


def loss_pct(r):
    return 100.0 * (r["to_chip"] - r["received"]) / r["to_chip"] if r["to_chip"] else 100.0


def echo_search(ctx, ifns):
    """Step the offered rate down until every port gets its frames back -> (rate offered, results) or (None, last)."""
    res, corrupt = None, 0
    for mbps in RATES:
        res = load(ctx, ifns, True, mbps)
        corrupt += sum(r["corrupt"] for r in res)
        if all(loss_pct(r) <= LOSS_PCT for r in res):
            return mbps or "max", res, corrupt
    return None, res, corrupt


def run(ctx):
    prepare(ctx)
    devs = kdriver.netdevs(ctx.hw.sh)
    ports = sorted(devs)
    ctx.check("S12_ports", ports == [net.PORT1, net.PORT2], "netdevs %s" % devs)
    linked = [devs[p] for p in ports if kdriver.carrier(ctx.hw.sh, devs[p])]
    if not ctx.check("S12_no_live_link", not linked, "%s has a link: the loopback would cut it; unplug it first"
                     % ", ".join(linked) if linked else "no port has a cable link"):
        return
    ctx.sleep(1.0)
    _, idle = ctx.avg_power(2.0)
    looped = []
    try:
        for p in ports:
            t = enter(ctx, devs[p])
            if ctx.check("S12_%s_loop_up" % p, t is not None, "%s link in PCS loopback: %s"
                         % (devs[p], "%.1f s" % t if t is not None else "none in 10 s")):
                looped.append(p)
        for p in looped:
            one_port(ctx, p, devs[p])
        if len(looped) == 2:
            both(ctx, [devs[p] for p in looped], idle)
    finally:
        try:
            left = leave(ctx)
            ok, note = not left, "chip reset and driver bound again; still in loopback: %s" % (left or "none")
        except (kdriver.DriverError, HwError, OSError) as e:  # recorded, so an Abort on its way out isn't replaced
            ok, note = False, "%s: %s. Reboot the Pi to reset the chip" % (type(e).__name__, e)
        ctx.check("S12_restored", ok, note)


def one_port(ctx, port, ifn):
    p = "S12_%s_" % port
    r = load(ctx, [ifn], False)[0]
    ctx.measure(p + "oneway_mbps", r["tx_mbps"], "Mbit/s", note="Pi to chip, 1514-byte frames, %d s" % RUN_S)
    rate, res, corrupt = echo_search(ctx, [ifn])
    report_echo(ctx, p, rate, res, corrupt)


def report_echo(ctx, p, rate, res, corrupt):
    ctx.record(p + "echo_offered", rate if rate is not None else "none", "Mbit/s",
               note="highest rate offered per port with <= %g %% lost" % LOSS_PCT)
    ctx.measure(p + "echo_mbps", sum(r["rx_mbps"] for r in res) if rate is not None else None, "Mbit/s",
                note="each way at the same time")
    ctx.record(p + "echo_loss_pct", max(loss_pct(r) for r in res), "%")
    ctx.record(p + "echo_pi_drops", sum(r["pi_drops"] for r in res), "count", note="lost in the Pi's socket")
    ctx.measure(p + "corrupt", corrupt, "count", note="frames back with wrong contents, all rates tried")


def both(ctx, ifns, idle_a):
    corrupt = 0
    for echo, name in ((False, "oneway"), (True, "echo")):
        res = load(ctx, ifns, echo)
        corrupt += sum(r["corrupt"] for r in res)
        got = [r["rx_mbps" if echo else "tx_mbps"] for r in res]
        ctx.measure("S12_both_%s_total_mbps" % name, sum(got), "Mbit/s", note="both ports flat out")
        ctx.record("S12_both_%s_split" % name, " / ".join("%.2f" % x for x in got), "Mbit/s", note="p0 / p1, flat out")
        each = None
        for mbps in RATES[1:]:
            res = load(ctx, ifns, echo, mbps)
            corrupt += sum(r["corrupt"] for r in res)
            got = [r["rx_mbps" if echo else "tx_mbps"] for r in res]
            if min(got) >= SUSTAIN * mbps and (not echo or all(loss_pct(r) <= LOSS_PCT for r in res)):
                each = min(got)
                break
        ctx.measure("S12_both_%s_each_mbps" % name, each, "Mbit/s", note="slower port, highest rate both sustain")
    ctx.measure("S12_both_corrupt", corrupt, "count", note="frames back with wrong contents, all rates tried")
    _, a = ctx.avg_power(1.0)
    ctx.record("S12_current_ma", a * 1000, "mA", note="loopback on, after the load; %.1f mA before" % (idle_a * 1000))
