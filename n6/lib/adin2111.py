"""ADIN2111 driver for MicroPython (OpenMV N6), generic SPI with CRC: this shield's straps, CFG1/CFG0 = 1/0.

Runs on the N6's stock firmware: nothing is flashed. Register use follows the Linux drivers adin1110.c and adin1100.c
(v6.18), which run this chip on the Pi, plus what the Pi taught us on board 0037 (docs/design-review/bristlemouth_0037.md).
Not bm_core's own ADIN2111 driver: that one speaks OPEN Alliance SPI, the mote's straps.

Only register headers and register values carry a CRC in this mode. Frames in the FIFOs carry none on the SPI wires, so a
wiring fault there shows up as a damaged frame, not as an error here.

Ports are 1 (BM1, J10) and 2 (BM2, J9), as in Bristlemouth; the chip itself counts from 0.
"""

import time

PHY_ID_ADIN2111 = 0x0283BCA1

# MAC registers (adin1110.c; counters: ADI's ADIN2111_mac_addr_rdef.h in bm_core)
PHY_ID, CONFIG1, CONFIG2 = 0x01, 0x04, 0x06
STATUS0, STATUS1, IMASK1, MDIOACC = 0x08, 0x09, 0x0D, 0x20
TX_FSIZE, TX, TX_SPACE, FIFO_SIZE = 0x30, 0x31, 0x32, 0x3E
RX_FSIZE, RX = (0x90, 0xC0), (0x91, 0xC1)
RX_CNT = (0xA0, 0xD0)  # first of 15 counters per port, in the order of COUNTERS
COUNTERS = ("rx", "rx_bcast", "rx_mcast", "rx_ucast", "rx_crc", "rx_align", "rx_length", "rx_phy",
            "tx", "tx_bcast", "tx_mcast", "tx_ucast", "rx_full", "rx_filtered", "rx_ifg")

SYNC = 1 << 15                                     # CONFIG1
CRC_APPEND, UNK2HOST = 1 << 5, (1 << 2 | 1 << 12)  # CONFIG2: chip adds the FCS; every frame of both ports to us
RX_RDY = (1 << 4, 1 << 17)                         # STATUS1, IMASK1
SPI_ERR = 1 << 10
FIFO_8K_RX = 0x02204042  # 8 kB receive memory per port instead of 4 (bringup/pi/patches/adin1110-fifo-size.patch)

# PHY registers as (MMD, address): adin1100.c, linux/mdio.h; LEDs: bringup/shieldtest/hw/mii.py
PMA_STAT1, PMA_BT1_CTRL, PMA_MSE = (1, 0x0001), (1, 0x0834), (1, 0x830B)
PCS_CTRL = (3, 0x08E6)
AN_CTRL, AN_ADV_H, AN_FORCED = (7, 0x0200), (7, 0x0204), (7, 0x8000)
SFT_RST, SFT_PD, CRSM_STAT = (0x1E, 0x8810), (0x1E, 0x8812), (0x1E, 0x8818)
DIGIO_PINMUX, LED_CNTRL = (0x1E, 0x8C56), (0x1E, 0x8C82)
SQI_FLOOR = (0x0A74, 0x084E, 0x0698, 0x053D, 0x0429, 0x034E, 0x02A0)  # adin_mse_sqi_map: MSE at or above [n] = SQI n

MAX_FRAME = 1518  # without FCS


class AdinError(Exception):
    pass


def _crc_table():
    t = bytearray(256)
    for i in range(256):
        c = i
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        t[i] = c
    return bytes(t)


_CRC = _crc_table()


def crc8(data):
    c = 0
    for b in data:
        c = _CRC[c ^ b]
    return c


class ADIN2111:
    """spi: machine.SPI in mode 0. cs: a function, cs(0) selects the chip."""

    def __init__(self, spi, cs):
        self.spi, self.cs = spi, cs
        self.crc_errors = 0   # register reads whose CRC was wrong (each is retried once)
        self.spi_errors = 0   # times the chip reported a bad CRC on something we wrote
        self._space = 0       # free bytes in the chip's transmit FIFO, counted down between reads
        self._rd, self._wr = {}, {}  # register -> 3-byte header
        self._t, self._r = bytearray(9), bytearray(9)
        self._w = bytearray(8)
        self._rm = memoryview(self._r)
        self._txb = bytearray(3 + 2 + MAX_FRAME + 4)
        self._txm = memoryview(self._txb)
        self._txb[0:3] = self._header(TX, True)
        self._rxb = bytearray(4 + 2 + MAX_FRAME + 8)
        self._rxm = memoryview(self._rxb)
        self._rxt = []  # per port: what we clock out while a frame comes in
        for p in (0, 1):
            b = bytearray(len(self._rxb))
            b[0:3] = self._header(RX[p], False)
            self._rxt.append(memoryview(b))

    # --- registers

    def _header(self, reg, write):
        d = self._wr if write else self._rd
        if reg not in d:
            h = bytes(((0xA0 if write else 0x80) | (reg >> 8) & 0x1F, reg & 0xFF))
            d[reg] = h + bytes((crc8(h),))
        return d[reg]

    def read(self, reg):
        t, r = self._t, self._r
        t[0:3] = self._header(reg, False)
        for _ in range(2):
            self.cs(0)
            self.spi.write_readinto(t, r)
            self.cs(1)
            if _CRC[_CRC[_CRC[_CRC[r[4]] ^ r[5]] ^ r[6]] ^ r[7]] == r[8]:
                return r[4] << 24 | r[5] << 16 | r[6] << 8 | r[7]
            self.crc_errors += 1
        raise AdinError("CRC wrong twice reading register 0x%02X: %s" % (reg, " ".join("%02X" % b for b in r)))

    def write(self, reg, value):
        w = self._w
        w[0:3] = self._header(reg, True)
        a, b, c, d = value >> 24 & 0xFF, value >> 16 & 0xFF, value >> 8 & 0xFF, value & 0xFF
        w[3], w[4], w[5], w[6] = a, b, c, d
        w[7] = _CRC[_CRC[_CRC[_CRC[a] ^ b] ^ c] ^ d]
        self.cs(0)
        self.spi.write(w)
        self.cs(1)

    # --- PHYs, over the chip's MDIO register. Clause 22 only, so MMD registers go through 0x0D / 0x0E as on Linux

    def _mdio(self, op, port, reg, value=0):
        self.write(MDIOACC, 1 << 28 | op << 26 | port << 21 | reg << 16 | value)
        for _ in range(100):
            v = self.read(MDIOACC)
            if v & 0x80000000:
                return v & 0xFFFF
        raise AdinError("PHY %d did not answer on MDIO" % port)

    def phy_read(self, port, mmd_reg):
        self._mdio(1, port, 0x0D, mmd_reg[0])
        self._mdio(1, port, 0x0E, mmd_reg[1])
        self._mdio(1, port, 0x0D, 0x4000 | mmd_reg[0])
        return self._mdio(3, port, 0x0E)

    def phy_write(self, port, mmd_reg, value):
        self._mdio(1, port, 0x0D, mmd_reg[0])
        self._mdio(1, port, 0x0E, mmd_reg[1])
        self._mdio(1, port, 0x0D, 0x4000 | mmd_reg[0])
        self._mdio(1, port, 0x0E, value)

    def phy_set(self, port, mmd_reg, clear, set_):
        self.phy_write(port, mmd_reg, self.phy_read(port, mmd_reg) & ~clear & 0xFFFF | set_)

    def _phy_wait(self, port, mask, want, what):
        for _ in range(50):
            if self.phy_read(port, CRSM_STAT) & mask == want:
                return
            time.sleep_ms(1)
        raise AdinError("PHY %d: %s took over 50 ms" % (port, what))

    # --- start

    def wait_ready(self, ms=200):
        """After a reset, read the ID until it is right. -> ms waited."""
        t0 = time.ticks_ms()
        v = None
        while time.ticks_diff(time.ticks_ms(), t0) < ms:
            time.sleep_ms(5)
            try:
                v = self.read(PHY_ID)
            except AdinError:
                continue
            if v == PHY_ID_ADIN2111:
                self.crc_errors = 0  # reads before the chip was ready don't count
                return time.ticks_diff(time.ticks_ms(), t0)
        raise AdinError("no ADIN2111: ID register reads %s, want 0x%08X. All 0 or all F: check power, MISO and CS"
                        % ("with a wrong CRC" if v is None else "0x%08X" % v, PHY_ID_ADIN2111))

    def check(self):
        """Raise if the chip lost power or was reset since start(). Call it a few times a second and switch the shield off on
        any error: the N6 has its own USB power, so CS and RST stay high into a dead chip. Nothing else notices reliably,
        because an unpowered chip reads as all zeros, and zeros carry a valid CRC."""
        if self.read(PHY_ID) != PHY_ID_ADIN2111 or not self.read(CONFIG1) & SYNC:
            raise AdinError("the ADIN2111 stopped answering or was reset: the shield lost power. Was the bus held on for the "
                            "whole test?")

    def start(self, ports=(1, 2)):
        """Bring the listed ports up and let frames through. Call once after a reset."""
        for p in (1, 2):
            if p not in ports:
                self.phy_write(p, SFT_PD, 1)
                continue
            self.phy_set(p, SFT_RST, 0, 1)
            time.sleep_ms(10)
            self._phy_wait(p, 1, 1, "reset")
            self.phy_write(p, SFT_PD, 0)  # port 2 is strapped to start asleep
            self._phy_wait(p, 2, 0, "wake-up")
            self.phy_set(p, AN_ADV_H, 0x3000, 0)  # 1.0 V signal only: AVDD is 1.8 V
            self.phy_set(p, DIGIO_PINMUX, 0x000E, 0)      # port LED: on with link, blinks with traffic
            self.phy_set(p, LED_CNTRL, 0x1F00, 0x8000)
        # Buffer split after the PHY resets (they undo it) and before SYNC (locked from then on)
        self.write(FIFO_SIZE, FIFO_8K_RX)
        v = self.read(FIFO_SIZE)
        if v != FIFO_8K_RX:
            raise AdinError("buffer split reads 0x%08X, wrote 0x%08X" % (v, FIFO_8K_RX))
        self.write(CONFIG2, CRC_APPEND | UNK2HOST)
        self.write(IMASK1, ~(RX_RDY[0] | RX_RDY[1] | SPI_ERR) & 0xFFFFFFFF)
        self.write(STATUS0, 0xFFF)
        self.write(CONFIG1, self.read(CONFIG1) | SYNC)
        self._space = 0

    # --- link

    def link(self, port):
        self.phy_read(port, PMA_STAT1)  # latched low: the second read is the state now
        return bool(self.phy_read(port, PMA_STAT1) & 4)

    def wait_link(self, port, ms=5000):
        """-> ms until the link came up, or None."""
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < ms:
            if self.link(port):
                return time.ticks_diff(time.ticks_ms(), t0)
            time.sleep_ms(10)
        return None

    def sqi(self, port):
        """Signal quality 0-7 and the raw mean square error behind it. 0 without a link."""
        mse = self.phy_read(port, PMA_MSE)
        if not self.link(port):
            return 0, mse
        for n in range(7):
            if mse >= SQI_FLOOR[n]:
                return n, mse
        return 7, mse

    def loopback(self, port):
        """What we send comes straight back inside the chip; nothing reaches the connector. Reset the chip to leave.
        Fixed settings as in shieldtest stage 12: no negotiation, master, 10BASE-T1L."""
        self.phy_set(port, AN_CTRL, 1 << 12, 0)
        self.phy_set(port, PMA_BT1_CTRL, 0x000F, 1 << 14 | 2)
        self.phy_set(port, PCS_CTRL, 0, 1 << 14)
        self.phy_set(port, AN_FORCED, 0, 1)

    def counters(self, port):
        base = RX_CNT[port - 1]
        return {n: self.read(base + i) for i, n in enumerate(COUNTERS)}

    # --- frames

    def send(self, port, frame):
        """Queue one Ethernet frame without FCS. -> False when the chip's transmit FIFO has no room: try again."""
        n = len(frame)
        if n > MAX_FRAME:
            raise ValueError("frame of %d bytes, most is %d" % (n, MAX_FRAME))
        size = (n if n > 60 else 60) + 2
        if self._space < size + 2:
            self._space = 2 * self.read(TX_SPACE)  # half-words
            if self._space < size + 2:
                return False
        self._space -= size + 2
        b = self._txb
        b[4] = port - 1  # b[3] stays 0
        b[5:5 + n] = frame
        end = 3 + ((size + 3) & ~3)
        for i in range(5 + n, end):  # padding only: at most 3 bytes for a long frame
            b[i] = 0
        self.write(TX_FSIZE, size)
        self.cs(0)
        self.spi.write(self._txm[:end])
        self.cs(1)
        return True

    def recv(self, ports=(1, 2)):
        """-> (port, frame without FCS) or None. The frame is only good until the next recv(): copy what you keep."""
        s = self.read(STATUS1)
        if s & SPI_ERR:
            self.spi_errors += 1
            self.write(STATUS1, SPI_ERR)
        for port in ports:
            i = port - 1
            if s & RX_RDY[i]:
                size = self.read(RX_FSIZE[i])  # frame header 2 + frame + FCS 4
                n = size - 6
                if n < 14 or n > MAX_FRAME:
                    raise AdinError("port %d: impossible frame size %d" % (port, size))
                end = 4 + ((size + 3) & ~3)
                self.cs(0)
                self.spi.write_readinto(self._rxt[i][:end], self._rxm[:end])
                self.cs(1)
                return port, self._rxm[6:6 + n]
        return None
