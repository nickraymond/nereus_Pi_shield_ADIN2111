"""TI INA232 power monitor (U4) on I2C0.

Facts (TI INA232 datasheet, SBOS...): registers 0h config, 1h shunt, 2h bus, 3h power, 4h current,
5h calibration, 3Eh manufacturer ID = 0x5449 ("TI"). Shunt LSB 2.5 uV (ADCRANGE 0), bus LSB 1.6 mV.
SHUNT_CAL = 0.00512 / (CURRENT_LSB x R_SHUNT). Power = 32 x CURRENT_LSB x POWER.
Board (production netlist): U4 is INA232A, A0 -> 3V3 (VS) -> address 0x41; IN+ = P_IN (BM2 side of R8),
IN- = VBUS, R8 = 10 mohm (UR73D1JTTD10L0F). So it only sees current entering through BM2 (J9).

Config value: AVG 16 (bits 11:9 = 010), VBUSCT and VSHCT 1.1 ms (100), mode continuous shunt+bus (111),
laid out as in the datasheet's configuration register; the stage reads it back, and unit 1 confirms it.
"""

ADDR = 0x41
REG_CONFIG = 0x00
REG_SHUNT = 0x01
REG_BUS = 0x02
REG_POWER = 0x03
REG_CURRENT = 0x04
REG_CAL = 0x05
REG_MFR_ID = 0x3E
MFR_ID = 0x5449

R_SHUNT = 0.010
CURRENT_LSB = 100e-6
SHUNT_CAL = round(0.00512 / (CURRENT_LSB * R_SHUNT))  # 5120
CONFIG = (0b010 << 9) | (0b100 << 6) | (0b100 << 3) | 0b111  # 0x0527
RESET = 0x8000


def _s16(v):
    return v - 0x10000 if v & 0x8000 else v


class Ina232:
    def __init__(self, i2c, addr=ADDR):
        self.i2c = i2c
        self.addr = addr

    def mfr_id(self):
        return self.i2c.read_word(self.addr, REG_MFR_ID)

    def setup(self):
        self.i2c.write_word(self.addr, REG_CONFIG, RESET)
        self.i2c.write_word(self.addr, REG_CONFIG, CONFIG)
        self.i2c.write_word(self.addr, REG_CAL, SHUNT_CAL)
        return (self.i2c.read_word(self.addr, REG_CONFIG), self.i2c.read_word(self.addr, REG_CAL))

    def bus_v(self):
        return self.i2c.read_word(self.addr, REG_BUS) * 1.6e-3

    def shunt_v(self):
        return _s16(self.i2c.read_word(self.addr, REG_SHUNT)) * 2.5e-6

    def current_a(self):
        return _s16(self.i2c.read_word(self.addr, REG_CURRENT)) * CURRENT_LSB

    def power_w(self):
        return self.i2c.read_word(self.addr, REG_POWER) * 32 * CURRENT_LSB
