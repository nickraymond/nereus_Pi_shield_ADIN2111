"""Raw register access to the ADIN2111 over SPI (generic SPI protocol, optional CRC8).

Frame format copied from the Linux driver adin1110.c (adin1110_read_reg / adin1110_write_reg):

  read : [CD | addr[12:8]] [addr[7:0]] [CRC(hdr) if crc] [TA 0x00] -> 4 data bytes [+ CRC(data)]
  write: [CD | WRITE | addr[12:8]] [addr[7:0]] [CRC(hdr) if crc] 4 data bytes [+ CRC(data)]

Without CRC a read header is 3 bytes (2 address bytes + one turnaround byte). The board straps
CFG1/CFG0 = 1/0, generic SPI with CRC (DESIGN, TRACKER S10), so crc=True is the default.
Used only while the kernel driver is unbound (stage 1); afterwards the driver owns the chip.
"""

from .crc8 import crc8

CD = 0x80
WRITE = 0x20

# Registers (adin1110.c names, ADIN2111 datasheet Rev. B)
REG_IDVER = 0x00
REG_PHY_ID = 0x01
REG_RESET = 0x03
REG_CONFIG1 = 0x04
REG_STATUS0 = 0x08
REG_STATUS1 = 0x09
REG_IMASK1 = 0x0D

PHY_ID_ADIN2111 = 0x0283BCA1  # ADIN2111_PHY_ID_VAL in adin1110.c
PHY_ID_ADIN1110 = 0x0283BC91
STATUS0_RESETC = 1 << 6  # "reset complete"; datasheet STATUS0 bit 6 (confirm on unit 1)


class CrcError(Exception):
    pass


class Adin:
    def __init__(self, spi, crc=True):
        self.spi = spi
        self.crc = crc
        self.crc_errors = 0

    def read(self, reg):
        hdr = [CD | ((reg >> 8) & 0x1F), reg & 0xFF]
        if self.crc:
            hdr.append(crc8(hdr))
        hdr.append(0x00)  # turnaround
        n_data = 5 if self.crc else 4
        rx = self.spi.xfer(hdr + [0x00] * n_data)
        data = rx[len(hdr):len(hdr) + 4]
        if self.crc:
            if crc8(data) != rx[len(hdr) + 4]:
                self.crc_errors += 1
                raise CrcError("CRC error reading reg 0x%03X: data %s crc 0x%02X"
                               % (reg, bytes(data).hex(), rx[len(hdr) + 4]))
        return int.from_bytes(bytes(data), "big")

    def write(self, reg, value):
        hdr = [CD | WRITE | ((reg >> 8) & 0x1F), reg & 0xFF]
        if self.crc:
            hdr.append(crc8(hdr))
        data = list((value & 0xFFFFFFFF).to_bytes(4, "big"))
        if self.crc:
            data.append(crc8(data))
        self.spi.xfer(hdr + data)
