"""Bosch BME280 (temperature, pressure, humidity) on the Qwiic port J3, I2C bus 3.

Used as a known-good breakout (Adafruit 2652, default address 0x77; 0x76 with SDO to GND) to prove that the
Qwiic bus carries real traffic. Register map and the floating-point compensation formulas are from the
BME280 datasheet (BST-BME280-DS002), section 4.2.3 and 8.1: chip id 0xD0 = 0x60, calibration 0x88..0xA1
and 0xE1..0xE7, data 0xF7..0xFE, ctrl_hum 0xF2, ctrl_meas 0xF4. One forced measurement, oversampling x1.
"""

import struct
import time

ADDRS = (0x77, 0x76)
CHIP_ID = 0x60
REG_ID = 0xD0
REG_RESET = 0xE0
REG_CTRL_HUM = 0xF2
REG_STATUS = 0xF3
REG_CTRL_MEAS = 0xF4
REG_DATA = 0xF7


def _s12(v):
    return v - 0x1000 if v & 0x800 else v


def parse_calib(c1, c2):
    """c1 = 26 bytes from 0x88, c2 = 7 bytes from 0xE1 -> dict of trimming values."""
    t1, t2, t3, p1, p2, p3, p4, p5, p6, p7, p8, p9 = struct.unpack("<HhhHhhhhhhhh", bytes(c1[:24]))
    cal = {"T1": t1, "T2": t2, "T3": t3, "P1": p1, "P2": p2, "P3": p3, "P4": p4, "P5": p5, "P6": p6,
           "P7": p7, "P8": p8, "P9": p9, "H1": c1[25]}
    cal["H2"] = struct.unpack("<h", bytes(c2[0:2]))[0]
    cal["H3"] = c2[2]
    cal["H4"] = _s12((c2[3] << 4) | (c2[4] & 0x0F))
    cal["H5"] = _s12((c2[5] << 4) | (c2[4] >> 4))
    cal["H6"] = struct.unpack("<b", bytes(c2[6:7]))[0]
    return cal


def compensate(cal, adc_t, adc_p, adc_h):
    """Datasheet 8.1 double-precision formulas -> (deg C, Pa, %RH)."""
    var1 = (adc_t / 16384.0 - cal["T1"] / 1024.0) * cal["T2"]
    var2 = (adc_t / 131072.0 - cal["T1"] / 8192.0) ** 2 * cal["T3"]
    t_fine = var1 + var2
    t = t_fine / 5120.0

    var1 = t_fine / 2.0 - 64000.0
    var2 = var1 * var1 * cal["P6"] / 32768.0
    var2 = var2 + var1 * cal["P5"] * 2.0
    var2 = var2 / 4.0 + cal["P4"] * 65536.0
    var1 = (cal["P3"] * var1 * var1 / 524288.0 + cal["P2"] * var1) / 524288.0
    var1 = (1.0 + var1 / 32768.0) * cal["P1"]
    if var1 == 0:
        p = None
    else:
        p = 1048576.0 - adc_p
        p = (p - var2 / 4096.0) * 6250.0 / var1
        var1 = cal["P9"] * p * p / 2147483648.0
        var2 = p * cal["P8"] / 32768.0
        p = p + (var1 + var2 + cal["P7"]) / 16.0

    h = None
    if adc_h is not None:
        v = t_fine - 76800.0
        v = (adc_h - (cal["H4"] * 64.0 + cal["H5"] / 16384.0 * v)) * (
            cal["H2"] / 65536.0 * (1.0 + cal["H6"] / 67108864.0 * v * (1.0 + cal["H3"] / 67108864.0 * v)))
        v = v * (1.0 - cal["H1"] * v / 524288.0)
        h = max(0.0, min(100.0, v))
    return t, p, h


class Bme280:
    def __init__(self, i2c, addr, sleep=time.sleep):
        self.i2c = i2c
        self.addr = addr
        self.sleep = sleep

    @classmethod
    def find(cls, i2c, sleep=time.sleep):
        for a in ADDRS:
            if i2c.probe(a):
                return cls(i2c, a, sleep)
        return None

    def chip_id(self):
        return self.i2c.read_block(self.addr, REG_ID, 1)[0]

    def read(self):
        """One forced conversion -> (deg C, hPa, %RH)."""
        cal = parse_calib(self.i2c.read_block(self.addr, 0x88, 26), self.i2c.read_block(self.addr, 0xE1, 7))
        self.i2c.write_byte(self.addr, REG_CTRL_HUM, 0x01)    # osrs_h x1 (applies on the ctrl_meas write)
        self.i2c.write_byte(self.addr, REG_CTRL_MEAS, 0x25)   # osrs_t x1, osrs_p x1, forced mode
        status = None
        for _ in range(50):                                   # x1/x1/x1 takes <= 9.3 ms (datasheet 9.1)
            self.sleep(0.005)
            status = self.i2c.read_block(self.addr, REG_STATUS, 1)[0]
            if not status & 0x08:
                break
        else:
            raise RuntimeError("BME280 at 0x%02X still measuring after 250 ms (status 0x%02X): check J3 and "
                               "the breakout's power" % (self.addr, status))
        d = self.i2c.read_block(self.addr, REG_DATA, 8)
        adc_p = (d[0] << 12) | (d[1] << 4) | (d[2] >> 4)
        adc_t = (d[3] << 12) | (d[4] << 4) | (d[5] >> 4)
        adc_h = (d[6] << 8) | d[7]
        t, p, h = compensate(cal, adc_t, adc_p, adc_h)
        return t, (p / 100.0 if p is not None else None), h
