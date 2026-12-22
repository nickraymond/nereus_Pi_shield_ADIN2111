"""Real hardware access on the Pi: I2C (smbus2), SPI (spidev), GPIO (pinctrl), PWM (sysfs), shell.

Imports of the Pi-only modules happen inside the constructors, so the package imports and its unit
tests run on any machine. Each failure names what to install (bringup/pi/setup_host.sh installs them).
"""

import glob
import os
import subprocess
import time


class HwError(Exception):
    pass


def _need(module, pkg):
    try:
        return __import__(module)
    except ImportError as e:
        raise HwError("Python module %s missing: sudo apt install %s (or run bringup/pi/setup_host.sh)"
                      % (module, pkg)) from e


class I2C:
    def __init__(self, bus):
        smbus2 = _need("smbus2", "python3-smbus2")
        self.bus_no = bus
        try:
            self.bus = smbus2.SMBus(bus)
        except FileNotFoundError as e:
            raise HwError("/dev/i2c-%d missing: check config.txt (bringup/pi/config.txt.snippet)" % bus) from e

    def read_word(self, addr, reg):
        b = self.bus.read_i2c_block_data(addr, reg, 2)
        return (b[0] << 8) | b[1]

    def write_word(self, addr, reg, val):
        self.bus.write_i2c_block_data(addr, reg, [(val >> 8) & 0xFF, val & 0xFF])

    def read_block(self, addr, reg, n):
        return list(self.bus.read_i2c_block_data(addr, reg, n))

    def write_byte(self, addr, reg, val):
        self.bus.write_byte_data(addr, reg, val & 0xFF)

    def probe(self, addr):
        try:
            self.bus.read_byte(addr)
            return True
        except OSError:
            return False


class SPI:
    def __init__(self, bus, cs, hz=1_000_000):
        spidev = _need("spidev", "python3-spidev")
        self.dev = spidev.SpiDev()
        try:
            self.dev.open(bus, cs)
        except FileNotFoundError as e:
            raise HwError("/dev/spidev%d.%d missing: the kernel driver still owns the chip, or spidev "
                          "is not loaded (modprobe spidev)" % (bus, cs)) from e
        self.dev.mode = 0
        self.dev.max_speed_hz = hz

    def set_speed(self, hz):
        self.dev.max_speed_hz = hz

    def xfer(self, data):
        return list(self.dev.xfer2(list(data)))

    def close(self):
        self.dev.close()


class GPIO:
    """GPIO through Raspberry Pi OS's `pinctrl` tool, which writes the pin registers directly.

    Not a gpiod/lgpio line claim on purpose: a claimed line is handed back to the kernel when the process
    exits, and pinctrl-bcm2835 then turns the pin into an input (unless persist_gpio_outputs=1), which
    would drop ADIN_PWR (R43 pull-down) and leave nSLEEP to the SoC's pull-up. A pinctrl setting stays
    after the runner exits. Pins owned by a kernel driver (GPIO24 while adin1110 is bound) are only
    driven by the stages while that driver is unbound.
    """

    def __init__(self, sh=None):
        self.sh = sh or Shell()
        rc, out = self.sh.run("pinctrl help")
        if rc == 127:
            raise HwError("`pinctrl` not found: it ships with Raspberry Pi OS (package raspi-utils)")

    def output(self, pin, level):
        self.sh.run("pinctrl set %d op %s" % (pin, "dh" if level else "dl"), check=True)

    def input(self, pin):
        return pinctrl_get(pin, run=self.sh.run)[2]

    def release(self, pin):
        pass  # nothing is claimed

    def close(self):
        pass


def pinctrl_get(pin, run=None):
    """Read mode and level of a pin owned by another driver: `pinctrl get N` (Raspberry Pi OS).

    Line looks like ' 16: ip    pd | hi // GPIO16 = input'. Returns (mode, pull, level 0/1).
    """
    out = (run or Shell().run)("pinctrl get %d" % pin)[1]
    left, _, right = out.partition("|")
    parts = left.split(":", 1)[1].split()
    mode = parts[0]
    pull = parts[1] if len(parts) > 1 else ""
    level = 1 if right.strip().startswith("hi") else 0
    return mode, pull, level


class PWM:
    """Hardware PWM through sysfs (dtoverlay=pwm-2chan,pin=18,func=2,pin2=13,func2=4)."""

    def __init__(self, chip=None):
        chips = sorted(glob.glob("/sys/class/pwm/pwmchip*"))
        if chip is None:
            if not chips:
                raise HwError("no /sys/class/pwm/pwmchip*: pwm-2chan overlay not loaded")
            chip = chips[0]
        self.chip = chip

    def _w(self, path, value):
        with open(path, "w") as f:
            f.write(str(value))

    def _ch(self, ch):
        p = "%s/pwm%d" % (self.chip, ch)
        if not os.path.isdir(p):
            self._w(self.chip + "/export", ch)
            for _ in range(50):
                if os.path.isdir(p):
                    break
                time.sleep(0.02)
        return p

    def set(self, ch, freq_hz, duty):
        p = self._ch(ch)
        period = int(1e9 / freq_hz)
        self._w(p + "/enable", 0)
        self._w(p + "/duty_cycle", 0)
        self._w(p + "/period", period)
        self._w(p + "/duty_cycle", int(period * max(0.0, min(1.0, duty))))
        self._w(p + "/enable", 1)

    def off(self, ch):
        p = "%s/pwm%d" % (self.chip, ch)
        if os.path.isdir(p):
            self._w(p + "/duty_cycle", 0)
            self._w(p + "/enable", 0)


class Started:
    """A command running in the background (Shell.start); output goes to a temp file, so no pipe fills up."""

    def __init__(self, cmd):
        import tempfile
        self._out = tempfile.TemporaryFile(mode="w+")
        self._p = subprocess.Popen(cmd, shell=True, stdout=self._out, stderr=subprocess.STDOUT, text=True,
                                   start_new_session=True)

    def poll(self):
        return self._p.poll()

    def kill(self):
        import signal as _signal
        if self._p.poll() is None:
            try:
                os.killpg(self._p.pid, _signal.SIGTERM)
                self._p.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                self._p.kill()
                self._p.wait()

    def output(self):
        self._out.seek(0)
        s = self._out.read()
        self._out.close()
        return s


class Shell:
    def start(self, cmd):
        return Started(cmd)

    def run(self, cmd, timeout=120, check=False):
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        if check and p.returncode != 0:
            raise HwError("command failed (%d): %s\n%s" % (p.returncode, cmd, p.stderr.strip()))
        return p.returncode, p.stdout + p.stderr

    def read(self, path):
        with open(path) as f:
            return f.read().strip()

    def write(self, path, value):
        with open(path, "w") as f:
            f.write(value)

    def exists(self, path):
        return os.path.exists(path)

    def listdir(self, path):
        return sorted(os.listdir(path)) if os.path.isdir(path) else []

    def realpath(self, path):
        return os.path.realpath(path)
