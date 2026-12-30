"""The shield on an OpenMV N6: pins, and switching the ADIN2111 on and off in the safe order.

Pins: n6_adapter rev 0.4 pin map. The rule behind the order (DESIGN "ADIN power and boot"): never hold CS, RST, SCK or
MOSI high while the ADIN is off, or the pin feeds the unpowered chip. That includes losing the bus in the middle of a run:
wrap what you do in try / finally: off(), and call ADIN2111.check() a few times a second (bench.run does).
"""

import time
from machine import SPI, Pin

from adin2111 import ADIN2111

CS, INT, RST, PWR = "P3", "P6", "P14", "P13"
SCK, MOSI, MISO = "P2", "P0", "P1"  # SPI bus 2
MHZ_MAX = 25  # the ADIN2111's limit


class Shield:
    def __init__(self, mhz=1):
        self.off()
        self.set_speed(mhz)

    def set_speed(self, mhz):
        self.spi_hz = int(min(mhz, MHZ_MAX) * 1000000)

    def off(self):
        for p in (CS, RST, SCK, MOSI, PWR):
            Pin(p, Pin.OUT, value=0)
        Pin(MISO, Pin.IN)
        self.adin = self.spi = None

    def on(self, force=False):
        """Power, reset and find the chip. -> ADIN2111, not started yet."""
        self.off()
        time.sleep_ms(50)
        rst = Pin(RST, Pin.OUT, value=0)
        Pin(PWR, Pin.OUT, value=1)
        time.sleep_ms(50)  # supplies up: 40 ms or more
        # 1.5 kohm on the shield pulls INT up to the ADIN's own 3.3 V; our weak pull-down shows a missing supply as 0
        self.int = Pin(INT, Pin.IN, Pin.PULL_DOWN)
        time.sleep_ms(1)
        if not self.int.value() and not force:
            self.off()
            raise OSError("the ADIN2111 has no power: INT (P6) stays low after PWR (P13) went high. Is the shield's 24 V on, "
                          "are P13, P6 and GND wired? (If D8 is lit, the check is wrong: use force=True)")
        cs = Pin(CS, Pin.OUT, value=1)
        self.spi = SPI(2, baudrate=self.spi_hz, polarity=0, phase=0)
        rst.value(1)
        self.adin = ADIN2111(self.spi, cs)
        self.ready_ms = self.adin.wait_ready()
        return self.adin
