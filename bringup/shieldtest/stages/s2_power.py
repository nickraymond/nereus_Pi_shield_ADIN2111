"""Stage 2: power monitor (INA232) on I2C0, then the board's power signature.

From this stage on the runner's watched sleep samples the INA232 (~10 Hz) into power.csv and aborts a
stage above its ceiling (limits.json ceilings_a). It is a monitor; the bench supply limit protects.
The INA232 only sees current that enters at BM2 (J9): power must be fed there. With power on BM1 (`--power-bm1`, a
Spotter on J10) the runner records every check of this current not tested (Context.unseen).
Last, the Qwiic port J3 (I2C3): a BME280 breakout plugged in before power-on must answer with sane
temperature, pressure and humidity (`--no-qwiic` leaves it out). `--detailed` also compares the temperature
with a room thermometer.
"""

from .. import pins
from ..hw import ads1115 as ads_mod
from ..hw import bme280 as bme_mod
from ..hw import ina232 as ina_mod
from ..hw import kdriver
from ..hw.linux import pinctrl_get

ID = "2"
NAME = "Power monitor (INA232) and power signature"


def setup_monitor(ctx):
    """Configure the INA232 and switch the power watch on. Used by every later stage."""
    cfg, cal = ctx.hw.ina.setup()
    ctx.power_ok = True
    return cfg, cal


def run(ctx):
    hw = ctx.hw
    found = sorted(a for a in range(0x03, 0x78) if hw.i2c0.probe(a))
    ctx.record("S2_i2c0_scan", " ".join("0x%02X" % a for a in found))
    ctx.check("S2_i2c0_devices", found == sorted([ina_mod.ADDR, ads_mod.ADDR]),
              "want 0x41 (INA232) and 0x48 (ADS1115) only; found %s" % found)
    if ina_mod.ADDR not in found:
        return
    mfr = hw.ina.mfr_id()
    ctx.check("S2_ina_mfr_id", mfr == ina_mod.MFR_ID, "read 0x%04X, want 0x5449 ('TI')" % mfr)
    cfg, cal = setup_monitor(ctx)
    ctx.check("S2_ina_config_readback", cfg & 0x1FFF == ina_mod.CONFIG & 0x1FFF,
              "config read back 0x%04X (bits 15-13 are reset/reserved: reset value 0x4127)" % cfg)
    ctx.check("S2_ina_cal_readback", cal == ina_mod.SHUNT_CAL, "calibration read back %d" % cal)
    ctx.sleep(0.2)

    v, a = ctx.avg_power(2.0)
    ctx.measure("S2_vbus_v", v, "V")
    ctx.measure("S2_current_ma", a * 1000, "mA")
    ctx.record("S2_power_w", v * a, "W")
    ctx.record("S2_shunt_mv", hw.ina.shunt_v() * 1000, "mV")

    # Signature: ADIN held in reset vs running (driver unbound while reset is held)
    sh = hw.sh
    kdriver.to_spidev(sh)
    try:
        hw.gpio.output(pins.ADIN_RST_N, 0)
        ctx.sleep(0.5)
        _, a_rst = ctx.avg_power(1.5)
    finally:  # an abort here must not leave the ADIN in reset and off its driver (QE S12 #6)
        hw.gpio.output(pins.ADIN_RST_N, 1)
        hw.gpio.release(pins.ADIN_RST_N)
        devs = kdriver.to_kernel(sh)
    for ifname in devs.values():
        sh.run("ip link set %s up" % ifname)
    ctx.sleep(1.0)
    _, a_run = ctx.avg_power(1.5)
    ctx.record("S2_adin_reset_ma", a_rst * 1000, "mA")
    ctx.record("S2_adin_running_ma", a_run * 1000, "mA")
    ctx.measure("S2_adin_delta_ma", (a_run - a_rst) * 1000, "mA")

    # Cheap coverage: I2C3 (Qwiic) pull-ups and J1 joints read high at idle
    for pin, key in ((pins.I2C3_SDA, "S2_i2c3_sda_high"), (pins.I2C3_SCL, "S2_i2c3_scl_high")):
        _, _, level = pinctrl_get(pin, run=sh.run)
        ctx.check(key, level == 1, "GPIO%d idle level (R10/R24 to PI_3V3)" % pin)
    if not ctx.opts.get("no_qwiic"):
        qwiic_bme280(ctx)

    if ctx.opts.get("detailed") and ctx.opts.get("uart_loopback"):
        ctx.ask("S2_uart_jumper", "Fit a jumper across J15 TX-RX (pins 3-4)", "action")
        ok, note = uart_loopback(sh)
        ctx.check("S2_uart_loopback", ok, note)
        ctx.ask("S2_uart_jumper_off", "Remove the J15 TX-RX jumper", "action")


def qwiic_bme280(ctx):
    bus = ctx.hw.i2c_factory(pins.I2C3_BUS)
    found = sorted(a for a in range(0x03, 0x78) if bus.probe(a))
    ctx.record("S2_i2c3_scan", " ".join("0x%02X" % a for a in found))
    bme = bme_mod.Bme280.find(bus, sleep=ctx.hw.clock.sleep)
    ctx.check("S2_bme280_found", bme is not None,
              "BME280 at 0x77 or 0x76 on Qwiic J3 (plug it in before power-on, or pass --no-qwiic)")
    if bme is None:
        return
    cid = bme.chip_id()
    ctx.check("S2_bme280_id", cid == bme_mod.CHIP_ID, "chip id 0x%02X at 0x%02X, want 0x60" % (cid, bme.addr))
    t, p, h = bme.read()
    ctx.measure("S2_bme280_t_c", t, "C")
    ctx.measure("S2_bme280_p_hpa", p, "hPa")
    ctx.measure("S2_bme280_rh_pct", h, "%")
    if ctx.opts.get("detailed"):
        from ..runner import parse_number
        room = parse_number(ctx.ask("S2_room_t_c", "Room thermometer reading next to the BME280, in degrees C"))
        ctx.measure("S2_bme280_t_delta_c", abs(t - room), "C")


GETTYS = "serial-getty@ttyS0.service serial-getty@ttyAMA0.service"


def uart_loopback(sh):
    """J15 TX-RX loopback on /dev/serial0, with the serial console's getty stopped so it can't read or echo."""
    sh.run("systemctl stop %s" % GETTYS)
    try:
        return _loop(sh)
    finally:
        sh.run("systemctl start %s" % GETTYS)


def _loop(sh):
    rc, out = sh.run("python3 - <<'EOF'\n"
                     "import os, termios, time\n"
                     "fd = os.open('/dev/serial0', os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)\n"
                     "a = termios.tcgetattr(fd); a[0]=a[1]=a[3]=0; a[2]=termios.CS8|termios.CREAD|termios.CLOCAL\n"
                     "a[4]=a[5]=termios.B115200; termios.tcsetattr(fd, termios.TCSANOW, a)\n"
                     "termios.tcflush(fd, termios.TCIOFLUSH); os.write(fd, b'NEREUS-LOOP'); time.sleep(0.2)\n"
                     "print(os.read(fd, 64))\nEOF")
    return "NEREUS-LOOP" in out, out.strip()[-80:]
