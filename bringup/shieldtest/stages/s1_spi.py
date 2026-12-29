"""Stage 1: SPI bus and ADIN2111.

Power policy (one rule for the suite): the ADIN is powered from boot by config.txt (gpio=23=op,dh) and
stays powered. This stage never switches ADIN_PWR off. It hands the chip from the kernel driver to
spidev, checks reset and the raw register interface at 1 / 10 / 25 MHz with CRC, then gives it back
and checks the MAC and PHY drivers bound.
"""

from .. import pins
from ..hw import adin as A
from ..hw import kdriver
from ..hw.linux import pinctrl_get
from ..runner import parse_number

ID = "1"
NAME = "SPI bus and ADIN2111"

SOAK_READS = 1000


def _poll_ready(ctx, dev, budget_s=0.2):
    """After a reset, read PHY_ID until it is right (SPI ready). Returns ms since release, or None.

    The first read waits 5 ms: SDO (MISO) carries the SPI_CFG0 strap, latched as reset is released, so
    the bus stays quiet for a moment (the kernel driver waits the datasheet's full 90 ms).
    """
    t0 = ctx.now()
    ctx.hw.clock.sleep(0.005)
    while ctx.now() - t0 < budget_s:
        try:
            if dev.read(A.REG_PHY_ID) == A.PHY_ID_ADIN2111:
                return (ctx.now() - t0) * 1000.0
        except A.CrcError:
            pass
        ctx.hw.clock.sleep(0.005)
    return None


def _is_adin1100(drv):
    return drv is not None and "ADIN1100" in drv.upper()


def run(ctx):
    hw, sh = ctx.hw, ctx.hw.sh
    rc, n = sh.run("dmesg | wc -l")
    dmesg_start = int(n.strip() or 0) if rc == 0 and n.strip().isdigit() else 0

    mode, pull, level = pinctrl_get(pins.ADIN_TIMER, run=sh.run)
    ctx.check("S1_gpio16_input", mode.startswith("ip"),
              "GPIO16 drives the SPI_CFG1 strap through R47: must be an input (pinctrl: %s %s)" % (mode, pull))
    ctx.record("S1_cfg1_level", level, note="GPIO16 reads the CFG1 strap node; 1 expected (JP3 -> VDDIO)")

    hw.gpio.output(pins.ADIN_PWR, 1)  # already high from config.txt; claiming keeps it high
    # D8 = the centre LED, "ADIN PWR": lit whenever ADIN_VDDIO is on (DESIGN D25, D41); dark before the Pi (Q15)
    ctx.look("S1_d8_lit", "Is the red centre LED D8 (ADIN PWR) lit?")
    if ctx.opts.get("detailed"):
        v = ctx.ask("S1_tp1_v", "Meter: TP1 ADIN_AVDD to GND, volts", "value")
        ctx.measure("S1_tp1_v", parse_number(v), "V", expect=(1.75, 1.85))
        v = ctx.ask("S1_tp2_v", "Meter: TP2 ADIN_VDDIO to GND, volts", "value")
        ctx.measure("S1_tp2_v", parse_number(v), "V", expect=(3.20, 3.40))

    # What the kernel bound before this stage touches it: the rebind below loads adin1100 and would hide a bad boot
    for port in sorted(kdriver.netdevs(sh)):
        drv = kdriver.phy_driver(sh, port)
        ctx.check("S1_phy_driver_before_%s" % port, _is_adin1100(drv),
                  "PHY driver before the test = %s (Generic PHY: run pi/adin_load_order.sh and reboot)" % drv)

    # Raw SPI: take the chip from the kernel driver; it is handed back in `finally`, whatever happens
    kdriver.to_spidev(sh)
    spi = None
    devs, back_err = None, None
    try:
        spi = hw.open_spi(1_000_000)
        dev = A.Adin(spi, crc=True)
        hw.gpio.output(pins.ADIN_RST_N, 0)
        ctx.sleep(0.001)  # > 10 us; < 1 us pulses are ignored (datasheet)
        hw.gpio.output(pins.ADIN_RST_N, 1)
        t_ms = _poll_ready(ctx, dev)
        ctx.measure("S1_adin_ready_ms", t_ms, "ms")
        try:
            st0 = dev.read(A.REG_STATUS0)
            ctx.record("S1_status0", "0x%08X" % st0)
            ctx.record("S1_resetc", bool(st0 & A.STATUS0_RESETC),
                       note="STATUS0.RESETC after hardware reset (bit 6; confirm on unit 1)")
            ctx.check("S1_status0_read", True)  # pass path too, so an earlier FAIL can clear (QE PR #43 r3)
        except A.CrcError as e:
            ctx.check("S1_status0_read", False, str(e))
        ctx.record("S1_int_low", hw.gpio.input(pins.ADIN_INT_N) == 0,
                   note="logged only: the datasheet does not promise INT after a hardware reset")
        # ~ADIN_RST stays driven high (pinctrl) until the kernel driver takes the pin back

        for hz, key in ((1_000_000, "S1_phy_id_1mhz"), (10_000_000, "S1_phy_id_10mhz"),
                        (25_000_000, "S1_phy_id_25mhz")):
            spi.set_speed(hz)
            try:
                ctx.measure(key, dev.read(A.REG_PHY_ID))
            except A.CrcError as e:
                ctx.check(key, False, str(e))

        dev.crc_errors = 0
        bad_id = 0
        for _ in range(SOAK_READS):
            try:
                if dev.read(A.REG_PHY_ID) != A.PHY_ID_ADIN2111:
                    bad_id += 1
            except A.CrcError:
                pass
        ctx.measure("S1_crc_errors", dev.crc_errors + bad_id, "count",
                    note="%d reads at 25 MHz; CRC errors %d, wrong ID %d" % (SOAK_READS, dev.crc_errors, bad_id))

        try:
            orig = dev.read(A.REG_IMASK1)
            probe = orig ^ (1 << 3)  # TX_RDY_IRQ mask bit, harmless while the driver is unbound
            dev.write(A.REG_IMASK1, probe)
            back = dev.read(A.REG_IMASK1)
            dev.write(A.REG_IMASK1, orig)
            ctx.check("S1_write_readback", back == probe, "IMASK1 wrote 0x%08X read 0x%08X" % (probe, back))
        except A.CrcError as e:
            ctx.check("S1_write_readback", False, str(e))
    finally:
        if spi is not None:
            spi.close()
        try:
            devs = kdriver.to_kernel(sh)  # back to the kernel driver
        except (kdriver.DriverError, OSError) as e:
            back_err = e

    if not ctx.check("S1_driver_bound", back_err is None,
                     "%s: %s" % (type(back_err).__name__, back_err) if back_err is not None else ""):
        return
    ctx.measure("S1_netdevs", len(devs), "count", note=str(devs))
    ctx.record("S1_ifnames", ",".join("%s=%s" % kv for kv in sorted(devs.items())))
    for port, ifname in sorted(devs.items()):
        drv = kdriver.phy_driver(sh, port)
        ctx.check("S1_phy_driver_%s" % port, _is_adin1100(drv),
                  "%s PHY driver = %s (Generic PHY means the adin1100 module is missing)" % (ifname, drv))
    _, dm = sh.run("dmesg | tail -n +%d | grep -i -E 'adin|spi0'" % (dmesg_start + 1))
    ctx.log.artifact("s1_dmesg.txt", dm)  # only lines logged since this stage started
    bad = [l for l in dm.splitlines() if any(w in l.lower() for w in ("error", "fail", "crc"))]
    ctx.check("S1_dmesg_clean", not bad, "; ".join(bad[:3]))
