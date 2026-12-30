"""PHY register access through the netdev's MII ioctls (adin1110.c: ndo_eth_ioctl -> phy_do_ioctl).

The adin1110 MDIO bus answers Clause 22 only (adin1110_mdio_read returns -EOPNOTSUPP for C45), so the
vendor MMD registers go through the Clause 22 MMD access pair 0x0D / 0x0E (IEEE 802.3 annex 22D; the same
fallback Zephyr's phy_adin2111.c uses). Needs root (SIOCSMIIREG checks CAP_NET_ADMIN); the runner is root.

Port LED (D9 on port 1's LED_1 pin, D10 on port 2's): two registers, from ADI's ADIN2111_phy_addr_rdef.h
(bm_core/drivers/adin2111, fetched by bm/build.sh), both on the tested port's PHY:
  DIGIO_PINMUX (MMD 0x1E, 0x8C56), reset 0xFE: DIGIO_LED1_PINMUX bits 3:1 = 7 "LED_1 output not enabled";
    0 routes the pin to LED_1 (DESIGN D25's "DIGIO_LED1_PINMUX" step).
  LED_CNTRL (MMD 0x1E, 0x8C82), reset 0x8E80: LED1_EN bit 15 already 1, LED1_FUNCTION bits 12:8 = 0x0E OFF;
    0 = LINKUP_TXRX_ACTIVITY (on with link, blinks with traffic).
The kernel drivers (adin1110.c, adin1100.c) touch neither, so D9 / D10 stay dark until these are set.

Limit: each step below is its own ioctl, and the kernel's PHY polling uses the same 0x0D / 0x0E pair
(phy_read_mmd on this Clause 22 bus) under a bus lock user space can't take. A poll landing between two of our
steps can send a write elsewhere. So every write is read back and retried (3 tries), and only these two
registers are ever written.
"""

import fcntl
import socket
import struct

SIOCGMIIPHY, SIOCGMIIREG, SIOCSMIIREG = 0x8947, 0x8948, 0x8949
MMD_CTRL, MMD_DATA = 0x0D, 0x0E
MMD_VS1 = 0x1E
DIGIO_PINMUX = 0x8C56
LED1_PINMUX_MASK = 0x000E     # bits 3:1; 0 = LED_1
LED_CNTRL = 0x8C82
LED1_EN = 1 << 15
LED1_FUNCTION_MASK = 0x1F00   # bits 12:8; 0 = LINKUP_TXRX_ACTIVITY
TRIES = 10  # under full traffic the kernel's 1 Hz poll spoils up to two reads in a row (0037, 2026-12-29)


class MiiError(OSError):
    pass


class Mii:
    def __init__(self):
        self._s = None

    def _sock(self):
        if self._s is None:
            self._s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        return self._s

    def _ioctl(self, ifname, req, phy, reg=0, val=0):
        buf = struct.pack("16sHHHH", ifname.encode(), phy, reg, val, 0).ljust(40, b"\0")
        out = fcntl.ioctl(self._sock().fileno(), req, buf)
        return struct.unpack("16sHHHH", out[:24])

    def phy_addr(self, ifname):
        return self._ioctl(ifname, SIOCGMIIPHY, 0)[1]

    def read(self, ifname, phy, reg):
        return self._ioctl(ifname, SIOCGMIIREG, phy, reg)[4]

    def write(self, ifname, phy, reg, val):
        self._ioctl(ifname, SIOCSMIIREG, phy, reg, val)


def mmd_read(mii, ifname, phy, devad, reg):
    mii.write(ifname, phy, MMD_CTRL, devad)
    mii.write(ifname, phy, MMD_DATA, reg)
    mii.write(ifname, phy, MMD_CTRL, 0x4000 | devad)
    return mii.read(ifname, phy, MMD_DATA)


def mmd_write(mii, ifname, phy, devad, reg, val):
    mii.write(ifname, phy, MMD_CTRL, devad)
    mii.write(ifname, phy, MMD_DATA, reg)
    mii.write(ifname, phy, MMD_CTRL, 0x4000 | devad)
    mii.write(ifname, phy, MMD_DATA, val)


def mmd_read_stable(mii, ifname, phy, devad, reg):
    """Read until two reads in a row agree, so a value from an interleaved access isn't written back."""
    last = mmd_read(mii, ifname, phy, devad, reg)
    for _ in range(TRIES):
        v = mmd_read(mii, ifname, phy, devad, reg)
        if v == last:
            return v
        last = v
    raise MiiError("MMD 0x%02X.0x%04X on %s: reads never agreed (last 0x%04X)" % (devad, reg, ifname, last))


def mmd_set(mii, ifname, phy, devad, reg, val):
    """Write and read back, retrying: the access pair is shared with the kernel's polling (see the top)."""
    got = None
    for _ in range(TRIES):
        mmd_write(mii, ifname, phy, devad, reg, val)
        got = mmd_read(mii, ifname, phy, devad, reg)
        if got == val:
            return got
    raise MiiError("MMD 0x%02X.0x%04X on %s: wrote 0x%04X, read back 0x%04X after %d tries"
                   % (devad, reg, ifname, val, got, TRIES))


def led1_on(mii, ifname):
    """Route LED_1 to the LED block and make it link + activity -> {register: (before, after)}."""
    phy = mii.phy_addr(ifname)
    pin = mmd_read_stable(mii, ifname, phy, MMD_VS1, DIGIO_PINMUX)
    led = mmd_read_stable(mii, ifname, phy, MMD_VS1, LED_CNTRL)
    pin2 = mmd_set(mii, ifname, phy, MMD_VS1, DIGIO_PINMUX, pin & ~LED1_PINMUX_MASK)
    led2 = mmd_set(mii, ifname, phy, MMD_VS1, LED_CNTRL, (led & ~LED1_FUNCTION_MASK) | LED1_EN)
    return {"DIGIO_PINMUX": (pin, pin2), "LED_CNTRL": (led, led2)}


def led1_ready(regs):
    """True when the read-back values route LED_1, enable it and pick link + activity."""
    pin, led = regs["DIGIO_PINMUX"][1], regs["LED_CNTRL"][1]
    return (pin & LED1_PINMUX_MASK) == 0 and bool(led & LED1_EN) and (led & LED1_FUNCTION_MASK) == 0
