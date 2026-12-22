"""PHY register access through the netdev's MII ioctls (adin1110.c: ndo_eth_ioctl -> phy_do_ioctl).

The adin1110 MDIO bus answers Clause 22 only (adin1110_mdio_read returns -EOPNOTSUPP for C45), so the
vendor MMD registers go through the Clause 22 MMD access pair 0x0D / 0x0E (IEEE 802.3 annex 22D; the same
fallback Zephyr's phy_adin2111.c uses). Needs root (SIOCSMIIREG checks CAP_NET_ADMIN); the runner is root.

LED_CNTRL (MMD 0x1E, 0x8C82; LED1_EN = bit 15, LED0_EN = bit 7) from Zephyr phy_adin2111.c. The kernel
drivers never touch it, and DESIGN D25 says LED_1 is off after reset, so D9 / D10 stay dark until it is set.
"""

import fcntl
import socket
import struct

SIOCGMIIPHY, SIOCGMIIREG, SIOCSMIIREG = 0x8947, 0x8948, 0x8949
MMD_CTRL, MMD_DATA = 0x0D, 0x0E
MMD_VS1 = 0x1E
LED_CNTRL = 0x8C82
LED1_EN = 1 << 15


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


def led1_on(mii, ifname):
    """Set LED1_EN on this port's PHY -> (LED_CNTRL before, after)."""
    phy = mii.phy_addr(ifname)
    before = mmd_read(mii, ifname, phy, MMD_VS1, LED_CNTRL)
    mmd_write(mii, ifname, phy, MMD_VS1, LED_CNTRL, before | LED1_EN)
    return before, mmd_read(mii, ifname, phy, MMD_VS1, LED_CNTRL)
