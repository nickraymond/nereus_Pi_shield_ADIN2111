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

ID = "1"
NAME = "SPI bus and ADIN2111"

SOAK_READS = 1000


def _poll_ready(ctx, dev, budget_s=0.2):
    """After a reset, read PHY_ID until it is right (SPI ready). Returns ms, or None."""
    t0 = ctx.now()
    while ctx.now() - t0 < budget_s:
        try:
            if dev.read(A.REG_PHY_ID) == A.PHY_ID_ADIN2111:
                return (ctx.now() - t0) * 1000.0
        except A.CrcError:
            pass
        ctx.hw.clock.sleep(0.005)
    return None


def run(ctx):
    hw, sh = ctx.hw, ctx.hw.sh

    mode, pull, level = pinctrl_get(pins.ADIN_TIMER, run=sh.run)
    ctx.check("S1_gpio16_input", mode.startswith("ip"),
              "GPIO16 drives the SPI_CFG1 strap through R47: must be an input (pinctrl: %s %s)" % (mode, pull))
    ctx.record("S1_cfg1_level", level, note="GPIO16 reads the CFG1 strap node; 1 expected (JP3 -> VDDIO)")

    hw.gpio.output(pins.ADIN_PWR, 1)  # already high from config.txt; claiming keeps it high
    if ctx.opts.get("detailed"):
        ctx.check("S1_d8_lit", ctx.ask("S1_d8_lit", "Is the red LED D8 (ADIN powered) lit?", "yesno"))
        v = ctx.ask("S1_tp1_v", "Meter: TP1 ADIN_AVDD to GND, volts", "value")
        ctx.measure("S1_tp1_v", float(v), "V", expect=(1.75, 1.85))
        v = ctx.ask("S1_tp2_v", "Meter: TP2 ADIN_VDDIO to GND, volts", "value")
        ctx.measure("S1_tp2_v", float(v), "V", expect=(3.20, 3.40))

    # Raw SPI: take the chip from the kernel driver
    kdriver.to_spidev(sh)
    spi = hw.open_spi(1_000_000)
    try:
        dev = A.Adin(spi, crc=True)
        hw.gpio.output(pins.ADIN_RST_N, 0)
        ctx.sleep(0.001)  # > 10 us; < 1 us pulses are ignored (datasheet)
        hw.gpio.output(pins.ADIN_RST_N, 1)
        t_ms = _poll_ready(ctx, dev)
        ctx.measure("S1_adin_ready_ms", t_ms, "ms")
        st0 = dev.read(A.REG_STATUS0)
        ctx.record("S1_status0", "0x%08X" % st0)
        ctx.record("S1_resetc", bool(st0 & A.STATUS0_RESETC),
                   note="STATUS0.RESETC after hardware reset (bit 6; confirm on unit 1)")
        ctx.record("S1_int_low", hw.gpio.input(pins.ADIN_INT_N) == 0,
                   note="logged only: the datasheet does not promise INT after a hardware reset")
        hw.gpio.release(pins.ADIN_RST_N)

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

        orig = dev.read(A.REG_IMASK1)
        probe = orig ^ (1 << 3)  # TX_RDY_IRQ mask bit, harmless while the driver is unbound
        dev.write(A.REG_IMASK1, probe)
        back = dev.read(A.REG_IMASK1)
        dev.write(A.REG_IMASK1, orig)
        ctx.check("S1_write_readback", back == probe, "IMASK1 wrote 0x%08X read 0x%08X" % (probe, back))
    finally:
        spi.close()

    # Back to the kernel driver
    try:
        devs = kdriver.to_kernel(sh)
    except kdriver.DriverError as e:
        ctx.check("S1_driver_bound", False, str(e))
        return
    ctx.measure("S1_netdevs", len(devs), "count", note=str(devs))
    ctx.record("S1_ifnames", ",".join("%s=%s" % kv for kv in sorted(devs.items())))
    for port, ifname in sorted(devs.items()):
        drv = kdriver.phy_driver(sh, ifname)
        ctx.check("S1_phy_driver_%s" % port, drv is not None and "ADIN1100" in drv.upper(),
                  "%s phydev driver = %s (Generic PHY means the adin1100 module is missing)" % (ifname, drv))
    _, dm = sh.run("dmesg | grep -i -E 'adin|spi0' | tail -n 40")
    ctx.log.artifact("s1_dmesg.txt", dm)
    bad = [l for l in dm.splitlines() if any(w in l.lower() for w in ("error", "fail", "crc"))]
    ctx.check("S1_dmesg_clean", not bad, "; ".join(bad[:3]))
