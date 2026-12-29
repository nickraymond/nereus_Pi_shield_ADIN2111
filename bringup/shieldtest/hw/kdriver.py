"""Hand the ADIN2111 between the kernel driver (adin1110) and spidev at runtime, and find its netdevs.

The overlay bringup/pi/adin2111-shield-overlay.dts binds spi0.0 to adin1110 at boot. Stage 1 needs raw
SPI, so it unbinds the driver and binds spidev through driver_override, then gives the chip back.
No reboot. All paths are sysfs; `sh` is a Shell (real or simulated).
"""

import time

SPI_DEV = "spi0.0"
DEV_PATH = "/sys/bus/spi/devices/" + SPI_DEV
DRV_ADIN = "/sys/bus/spi/drivers/adin1110"
DRV_SPIDEV = "/sys/bus/spi/drivers/spidev"


class DriverError(Exception):
    pass


def bound_driver(sh):
    p = DEV_PATH + "/driver"
    if not sh.exists(p):
        return None
    return sh.realpath(p).rsplit("/", 1)[-1]


def to_spidev(sh):
    if not sh.exists(DEV_PATH):
        raise DriverError("%s missing: the adin2111-shield overlay is not loaded (config.txt)" % DEV_PATH)
    if bound_driver(sh) == "spidev":
        return
    if bound_driver(sh) == "adin1110":
        sh.write(DRV_ADIN + "/unbind", SPI_DEV)
    sh.run("modprobe spidev")
    sh.write(DEV_PATH + "/driver_override", "spidev")
    sh.write(DRV_SPIDEV + "/bind", SPI_DEV)
    for _ in range(50):
        if sh.exists("/dev/spidev0.0"):
            return
        time.sleep(0.02)
    raise DriverError("/dev/spidev0.0 did not appear after binding spidev")


def to_kernel(sh, timeout=5.0):
    if bound_driver(sh) == "adin1110":
        return netdevs(sh)
    if bound_driver(sh) == "spidev":
        sh.write(DRV_SPIDEV + "/unbind", SPI_DEV)
    sh.write(DEV_PATH + "/driver_override", "\n")
    sh.run("modprobe adin1110")
    if bound_driver(sh) != "adin1110":
        sh.write(DRV_ADIN + "/bind", SPI_DEV)
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        devs = netdevs(sh)
        if len(devs) == 2:
            return devs
        time.sleep(0.1)
    raise DriverError("adin1110 bound but %d netdevs appeared (want 2); see dmesg" % len(netdevs(sh)))


def netdevs(sh):
    """{'p0': 'eth0', 'p1': 'eth1'} from phys_port_name (adin1110.c: "p%d", nr 0 = port 1)."""
    out = {}
    for name in sh.listdir(DEV_PATH + "/net"):
        try:
            port = sh.read("/sys/class/net/%s/phys_port_name" % name)
        except OSError:
            port = name
        out[port] = name
    return out


def phy_driver(sh, port):
    """Driver bound to the PHY of port 'p0' / 'p1', or None. Read from the MDIO bus (PHY address = port + 1):
    adin1110 makes no /sys/class/net/<if>/phydev link (board 0037, kernel 6.18, 2026-12-29)."""
    p = "/sys/bus/mdio_bus/devices/%s:%02x/driver" % (SPI_DEV, int(port[1:]) + 1)
    if not sh.exists(p):
        return None
    return sh.realpath(p).rsplit("/", 1)[-1]


def carrier(sh, ifname):
    try:
        return sh.read("/sys/class/net/%s/carrier" % ifname) == "1"
    except OSError:
        return False
