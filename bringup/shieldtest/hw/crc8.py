"""CRC-8 used by the ADIN2111 generic SPI protocol.

The Linux driver (drivers/net/ethernet/adi/adin1110.c) builds its table with
crc8_populate_msb(table, 0x07) and calls crc8(table, data, len, 0): polynomial
x^8 + x^2 + x + 1, MSB first, initial value 0, no final XOR. That is the plain
CRC-8 (SMBus PEC) whose check value over b"123456789" is 0xF4.
"""

POLY = 0x07


def _make_table():
    table = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = ((crc << 1) ^ POLY) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
        table.append(crc)
    return table


_TABLE = _make_table()


def crc8(data, init=0):
    crc = init
    for b in data:
        crc = _TABLE[crc ^ b]
    return crc
