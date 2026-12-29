"""Hardware bundle handed to every stage: real (on the Pi) or simulated (`--sim`, tests)."""

import time

from .. import pins
from .ads1115 import Ads1115
from .ina232 import Ina232


class RealClock:
    def monotonic(self):
        return time.monotonic()

    def sleep(self, s):
        time.sleep(s)


class Hw:
    def __init__(self, i2c0, gpio, pwm, sh, clock, spi_factory, i2c_factory, sim_board=None, mii=None, ethloop=None):
        self.i2c0 = i2c0
        self.gpio = gpio
        self.pwm = pwm
        self.sh = sh
        self.clock = clock
        self.spi_factory = spi_factory
        self.i2c_factory = i2c_factory
        self.ina = Ina232(i2c0)
        self.ads = Ads1115(i2c0, sleep=clock.sleep)
        self.sim = sim_board
        self.mii = mii  # PHY registers through the netdev (hw/mii.py)
        self.ethloop = ethloop  # frames through a port's loopback (hw/ethloop.py)

    def open_spi(self, hz):
        return self.spi_factory(hz)

    def close(self):
        try:
            self.gpio.close()
        except Exception:
            pass


def make_hw(sim=False, sim_board=None):
    if sim:
        from . import sim as s
        from .ethloop import SimEthLoop
        board = sim_board or s.SimBoard()
        return Hw(s.SimI2C(board, pins.I2C0_BUS), s.SimGPIO(board), s.SimPWM(board), s.SimShell(board),
                  board.clock, lambda hz: _sim_spi(s, board, hz), lambda bus: s.SimI2C(board, bus),
                  sim_board=board, mii=s.SimMii(board), ethloop=SimEthLoop(board))
    from . import linux
    from .ethloop import EthLoop
    from .mii import Mii
    sh = linux.Shell()
    return Hw(linux.I2C(pins.I2C0_BUS), linux.GPIO(sh), _LazyPWM(), sh, RealClock(),
              lambda hz: linux.SPI(pins.SPI_BUS, pins.SPI_CS, hz), linux.I2C, mii=Mii(), ethloop=EthLoop())


def _sim_spi(s, board, hz):
    spi = s.SimSPI(board)
    spi.set_speed(hz)
    return spi


class _LazyPWM:
    """Open the sysfs PWM chip on first use, so stages 1-3 run even before the overlay is fixed."""

    def __init__(self):
        self._p = None

    def _get(self):
        if self._p is None:
            from .linux import PWM
            self._p = PWM()
        return self._p

    def set(self, ch, freq_hz, duty):
        self._get().set(ch, freq_hz, duty)

    def off(self, ch):
        """Also stops PWM left running by an earlier process that died (sysfs state outlives it)."""
        try:
            self._get().off(ch)
        except Exception:
            pass
