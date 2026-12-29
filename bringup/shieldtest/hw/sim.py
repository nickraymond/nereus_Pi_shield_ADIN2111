"""A simulated shield + Pi, so every stage runs without hardware (unit tests, dry runs).

The model is coarse on purpose: rails, ADIN power/reset, INA232 and ADS1115 registers, motor and
payload loads, and the sysfs/commands the stages read. Faults can be injected through `SimBoard.fault`
to prove that the stages catch them (tests/test_stages.py).
"""

import re

from . import adin as adin_mod
from . import ina232 as ina_mod
from . import ads1115 as ads_mod
from . import bme280 as bme_mod
from .crc8 import crc8
from .. import pins


class Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


class SimBoard:
    def __init__(self, clock=None):
        self.clock = clock or Clock()
        self.vbus = 24.0
        self.gpio = {pins.ADIN_PWR: 1, pins.ADIN_RST_N: 1, pins.MOTOR_NSLEEP: 0, pins.PAYLOAD_EN: 0}
        self.reset_release_t = 0.0
        self.payload_on_t = 0.0
        self.pwm = {0: 0.0, 1: 0.0}
        self.motor_load = 22.0
        self.payload_load = 1000.0
        self.j8_plug = False
        self.feed = "J9"            # where bus power enters: J9 (INA232 shunt R8 in path) or J10
        self.fault = set()          # e.g. {"adin_id", "crc", "ina_missing", "motor_open", "payload_dead"}
        self.adin_regs = {adin_mod.REG_PHY_ID: adin_mod.PHY_ID_ADIN2111, adin_mod.REG_STATUS0: 0,
                          adin_mod.REG_IMASK1: 0x00001FFF, adin_mod.REG_IDVER: 0x0}
        self.ads_cfg = 0x8583
        self.ads_conv_done_t = 0.0
        self.ads_comp = False
        self.ads_lo, self.ads_hi = 0x8000, 0x7FFF
        self.ina_regs = {}
        self.driver = "adin1110"
        self.n_spi_reads = 0

    # --- physics -------------------------------------------------------------------------
    def adin_on(self):
        return self.gpio.get(pins.ADIN_PWR, 0) == 1

    def adin_running(self):
        return self.adin_on() and self.gpio.get(pins.ADIN_RST_N, 0) == 1 \
            and self.clock.monotonic() - self.reset_release_t >= 0.05

    def motor_current(self):
        if self.gpio.get(pins.MOTOR_NSLEEP, 0) != 1 or "motor_open" in self.fault or not self.motor_load:
            return 0.0
        d1, d2 = self.pwm[pins.PWM_CHANNEL_IN1], self.pwm[pins.PWM_CHANNEL_IN2]
        drive = abs(d1 - d2)  # both high = brake, both low = coast
        return 5.0 / self.motor_load * drive

    def payload_current(self):
        if self.gpio.get(pins.PAYLOAD_EN, 0) != 1 or "payload_dead" in self.fault or not self.payload_load:
            return 0.0
        return min(self.vbus / self.payload_load, 0.73)

    def payload_fault(self):
        return self.gpio.get(pins.PAYLOAD_EN, 0) == 1 and self.payload_load \
            and self.vbus / self.payload_load > 0.73

    def input_current(self):
        i = 0.003 + 0.080
        if self.adin_on():
            i += 0.0040 if self.adin_running() else 0.0020
        i += self.motor_current() * 5.0 / 0.85 / self.vbus
        i += self.payload_current()
        if "overcurrent" in self.fault:
            i += 0.5
        if "overcurrent_2a" in self.fault:  # two-board stages (7, 8, 11) run under a 0.6 A ceiling
            i += 2.0
        return i if self.feed == "J9" else 0.0  # fed at J10: the shunt on J9 sees nothing

    def ain(self, ch):
        if ch == 0:
            awake = 0.0097 if self.gpio.get(pins.MOTOR_NSLEEP, 0) == 1 else 0.0  # offset seen on board 0037
            return awake + self.motor_current() * 100e-6 * 4020
        if ch == 1:
            return 3.31 if self.j8_plug else 0.0004
        return 0.0

    # --- GPIO-driven inputs ---------------------------------------------------------------
    def read_pin(self, pin):
        if pin == pins.ADIN_INT_N:
            return 0 if self.adin_running() else 1
        if pin == pins.PAYLOAD_FAULT_N:
            off = self.gpio.get(pins.PAYLOAD_EN, 0) != 1  # low in shutdown and during the 140 ms soft start too
            return 0 if self.payload_fault() or off or self.clock.monotonic() - self.payload_on_t < 0.14 else 1
        if pin == pins.ADC_ALERT_N:
            if self.ads_comp and self.clock.monotonic() >= self.ads_conv_done_t:
                return 0
            return 1
        if pin in (pins.ADIN_TIMER, pins.I2C3_SDA, pins.I2C3_SCL):
            return 0 if ("i2c3_stuck" in self.fault and pin != pins.ADIN_TIMER) else 1
        return self.gpio.get(pin, 0)

    def write_pin(self, pin, level):
        if pin == pins.ADIN_RST_N and level == 1 and self.gpio.get(pin) != 1:
            self.reset_release_t = self.clock.monotonic()
            self.adin_regs[adin_mod.REG_STATUS0] |= adin_mod.STATUS0_RESETC
        if pin == pins.PAYLOAD_EN and level == 1 and self.gpio.get(pin) != 1:
            self.payload_on_t = self.clock.monotonic()
        self.gpio[pin] = level


class SimI2C:
    def __init__(self, board, bus):
        self.b = board
        self.bus = bus

    def _devices(self):
        if self.bus == pins.I2C3_BUS:
            return set() if "bme_missing" in self.b.fault else {0x77}
        if self.bus != pins.I2C0_BUS:
            return set()
        d = {ads_mod.ADDR}
        if "ina_missing" not in self.b.fault:
            d.add(ina_mod.ADDR)
        return d

    def probe(self, addr):
        return addr in self._devices()

    def read_word(self, addr, reg):
        if addr not in self._devices():
            raise OSError(121, "Remote I/O error")
        b = self.b
        if addr == ina_mod.ADDR:
            cal = b.ina_regs.get(ina_mod.REG_CAL, 0)
            i = b.input_current() * (1.02 if "ina_gain" in b.fault else 1.0)
            if reg == ina_mod.REG_MFR_ID:
                return ina_mod.MFR_ID
            if reg == ina_mod.REG_BUS:
                return int(round(b.vbus / 1.6e-3))
            if reg == ina_mod.REG_SHUNT:
                return int(round(i * ina_mod.R_SHUNT / 2.5e-6)) & 0xFFFF
            if reg == ina_mod.REG_CURRENT:
                return int(round(i / ina_mod.CURRENT_LSB)) & 0xFFFF if cal else 0
            if reg == ina_mod.REG_POWER:
                return int(round(i * b.vbus / (32 * ina_mod.CURRENT_LSB))) if cal else 0
            return b.ina_regs.get(reg, 0)
        if reg == ads_mod.REG_CONFIG:
            done = b.clock.monotonic() >= b.ads_conv_done_t
            return (b.ads_cfg & 0x7FFF) | (0x8000 if done else 0)
        if reg == ads_mod.REG_CONV:
            mux = (b.ads_cfg >> 12) & 0x7
            fsr = {v: k for k, v in ads_mod.PGA.items()}[(b.ads_cfg >> 9) & 0x7]
            v = b.ain(mux - 0b100)
            return int(max(-32768, min(32767, round(v / fsr * 32768)))) & 0xFFFF
        if reg == ads_mod.REG_LO:
            return b.ads_lo
        if reg == ads_mod.REG_HI:
            return b.ads_hi
        return 0

    def read_block(self, addr, reg, n):
        if addr not in self._devices():
            raise OSError(121, "Remote I/O error")
        return [SIM_BME_REGS.get(reg + i, 0) for i in range(n)]

    def write_byte(self, addr, reg, val):
        if addr not in self._devices():
            raise OSError(121, "Remote I/O error")

    def write_word(self, addr, reg, val):
        if addr not in self._devices():
            raise OSError(121, "Remote I/O error")
        b = self.b
        if addr == ina_mod.ADDR:
            if reg == ina_mod.REG_CONFIG and val & 0x8000:
                b.ina_regs = {}
                return
            b.ina_regs[reg] = val
            return
        if reg == ads_mod.REG_CONFIG:
            b.ads_cfg = val
            if val & 0x8000:
                dr = (val >> 5) & 0x7
                b.ads_conv_done_t = b.clock.monotonic() + 1.0 / {0: 8, 4: 128}.get(dr, 128)
                b.ads_comp = (val & 0x3) != 0b11 and b.ads_hi & 0x8000 and not (b.ads_lo & 0x8000)
        elif reg == ads_mod.REG_LO:
            b.ads_lo = val
        elif reg == ads_mod.REG_HI:
            b.ads_hi = val


def _sim_bme_regs():
    """BME280 registers: T and P trimming and raw values from the BMP280 datasheet's worked example
    (BST-BMP280-DS001 3.12: 25.08 degC, 100653.27 Pa); H trimming made up, giving 43.9 %RH."""
    import struct
    c1 = struct.pack("<HhhHhhhhhhhh", 27504, 26435, -1000, 36477, -10685, 3024, 2855, 140, -7, 15500,
                     -14600, 6000) + bytes([0, 75])
    h4, h5 = 313, 50
    c2 = struct.pack("<hB", 362, 0) + bytes([h4 >> 4, (h4 & 0xF) | ((h5 & 0xF) << 4), h5 >> 4, 30])
    adc_p, adc_t, adc_h = 415148, 519888, 28000
    data = [adc_p >> 12, (adc_p >> 4) & 0xFF, (adc_p & 0xF) << 4, adc_t >> 12, (adc_t >> 4) & 0xFF,
            (adc_t & 0xF) << 4, adc_h >> 8, adc_h & 0xFF]
    regs = {bme_mod.REG_ID: bme_mod.CHIP_ID, bme_mod.REG_STATUS: 0}
    regs.update({0x88 + i: v for i, v in enumerate(c1)})
    regs.update({0xE1 + i: v for i, v in enumerate(c2)})
    regs.update({bme_mod.REG_DATA + i: v for i, v in enumerate(data)})
    return regs


SIM_BME_REGS = _sim_bme_regs()


class SimMii:
    """PHY registers behind the netdevs: just enough for LED_CNTRL through the MMD access pair."""

    def __init__(self, board):
        self.b = board
        # ADI reset values (ADIN2111_phy_addr_rdef.h): DIGIO_PINMUX 0xFE (LED_1 not routed), LED_CNTRL 0x8E80
        self.mmd = {(phy, 0x1E, reg): v for phy in (1, 2) for reg, v in ((0x8C56, 0xFE), (0x8C82, 0x8E80))}
        self.ctrl = {}     # phy -> (devad, reg, data_mode)

    def phy_addr(self, ifname):
        return {"eth0": 1, "eth1": 2}[ifname]

    def read(self, ifname, phy, reg):
        devad, r, _ = self.ctrl[phy]
        if "mii_error" in self.b.fault:
            raise OSError(95, "Operation not supported")
        return self.mmd.get((phy, devad, r), 0x0000)

    def write(self, ifname, phy, reg, val):
        devad, r, data = self.ctrl.get(phy, (0, 0, False))
        if reg == 0x0D:
            self.ctrl[phy] = (val & 0x1F, r, bool(val & 0x4000))
        elif reg == 0x0E and not data:
            self.ctrl[phy] = (devad, val, False)
        elif reg == 0x0E and "led_stuck" not in self.b.fault:
            self.mmd[(phy, devad, r)] = val


class SimSPI:
    def __init__(self, board):
        self.b = board
        self.hz = 1_000_000

    def set_speed(self, hz):
        self.hz = hz

    def close(self):
        pass

    def xfer(self, data):
        b = self.b
        n = len(data)
        if not b.adin_running():
            return [0] * n
        write = bool(data[0] & adin_mod.WRITE)
        reg = ((data[0] & 0x1F) << 8) | data[1]
        if write:
            b.adin_regs[reg] = int.from_bytes(bytes(data[3:7]), "big")
            return [0] * n
        b.n_spi_reads += 1
        val = b.adin_regs.get(reg, 0)
        if "adin_id" in b.fault and reg == adin_mod.REG_PHY_ID:
            val = 0x0283BC91
        payload = list(val.to_bytes(4, "big"))
        c = crc8(payload)
        if "crc" in b.fault and self.hz >= 25_000_000 and b.n_spi_reads % 97 == 0:
            c ^= 0x01
        return [0] * 4 + payload + [c]


class SimGPIO:
    def __init__(self, board):
        self.b = board

    def output(self, pin, level):
        self.b.write_pin(pin, int(level))

    def input(self, pin):
        return self.b.read_pin(pin)

    def release(self, pin):
        pass

    def close(self):
        pass


class SimPWM:
    def __init__(self, board):
        self.b = board

    def set(self, ch, freq_hz, duty):
        self.b.pwm[ch] = max(0.0, min(1.0, duty))

    def off(self, ch):
        self.b.pwm[ch] = 0.0


class SimShell:
    """Fake sysfs and command outputs for kdriver, netdev and the network stages."""

    def __init__(self, board):
        self.b = board
        self.carrier = {"eth0": "1", "eth1": "1"}
        self.phy_driver = "ADIN1100"
        self.phy_driver_boot = None  # set to "Generic PHY": bound at boot, gone after a rebind (board 0037)
        self.iperf_mbps = 8.9
        self.udp_backpressure = False  # True: a slow link holds the UDP sender back, nothing is lost (QE S12 PR51 #1)
        self.commands = []

    def start(self, cmd):
        rc, out = self.run(cmd)

        class Done:
            def poll(self):
                return rc

            def kill(self):
                pass

            def output(self):
                return out
        return Done()

    def run(self, cmd, timeout=120, check=False):
        self.commands.append(cmd)
        if cmd.startswith("ssh "):
            if "fault_peer_down" in self.b.fault:
                return 255, "ssh: connect to host nsref port 22: No route to host"
            if "/carrier" in cmd:
                return 0, "eth1\n"
            if "ip -6 -o addr" in cmd:
                return 0, "3: eth1    inet6 fe80::4e:53ff:fe00:2/64 scope link \\       valid_lft forever"
            return 0, ""
        if cmd.startswith("pinctrl get"):
            pin = int(cmd.split()[-1])
            mode = "ip" if pin in (pins.ADIN_TIMER, pins.I2C3_SDA, pins.I2C3_SCL) else "op"
            lvl = "hi" if self.b.read_pin(pin) else "lo"
            return 0, " %d: %s    pn | %s // GPIO%d" % (pin, mode, lvl, pin)
        if cmd.startswith("dmesg"):
            return 0, "[    5.1] adin1110 spi0.0: ADIN2111 detected\n"
        if cmd.startswith("cat /proc/uptime"):
            return 0, "%.2f 100.0" % self.b.clock.monotonic()
        if cmd.startswith("ethtool"):
            return 0, "Settings for eth0:\n\tSpeed: 10Mb/s\n\tSQI: 7/7\n\tLink detected: yes\n"
        if cmd.startswith("ping"):
            return 0, "1000 packets transmitted, 1000 received, 0% packet loss, time 10s\n" \
                      "rtt min/avg/max/mdev = 1.1/1.4/2.0/0.1 ms"
        if cmd.startswith("ip -s"):
            return 0, ("2: eth0: <UP>\n    RX:  bytes packets errors dropped  missed   mcast\n"
                       "      1000 10 0 0 0 0\n    TX:  bytes packets errors dropped carrier collsns\n"
                       "      1000 10 0 0 0 0\n")
        if "iperf3" in cmd and "-c" in cmd:
            bps = self.iperf_mbps * 1e6
            if "-u" in cmd:  # offered rate from -b; anything above the link's rate is lost
                m = re.search(r"-b ([0-9.]+)M", cmd)
                offered = float(m.group(1)) if m else 1.0
                got = min(offered, self.iperf_mbps)
                lost = 0.0 if self.udp_backpressure else max(0.0, (offered - self.iperf_mbps) / offered * 100)
                return 0, ('{"end":{"sum":{"bits_per_second":%f,"lost_percent":%f,"jitter_ms":0.5},'
                           '"sum_received":{"bits_per_second":%f}}}' % (got * 1e6, lost, got * 1e6))
            return 0, ('{"end":{"sum_sent":{"bits_per_second":%f,"retransmits":0},'
                       '"sum_received":{"bits_per_second":%f}}}' % (bps, bps * 0.99))
        if cmd.startswith("ip -6 -o addr"):
            return 0, "3: eth0    inet6 fe80::4e:53ff:fe00:1/64 scope link \\       valid_lft forever"
        if "NEREUS-LOOP" in cmd:
            return 0, "b'NEREUS-LOOP'" if "uart_open" not in self.b.fault else "b''"
        if cmd.startswith("timeout") and "tcpdump" in cmd:
            return 0, "\n".join("12:00:%02d IP6 fe80::1 > ff02::1: ip-proto-188 40" % i for i in range(30))
        return 0, ""

    def _sys(self, path):
        net = "/sys/class/net/"
        if path.startswith(net):
            name, _, leaf = path[len(net):].partition("/")
            if leaf == "phys_port_name":
                return {"eth0": "p0", "eth1": "p1"}[name]
            if leaf == "carrier":
                return self.carrier[name]
        raise OSError(2, "No such file: " + path)

    def read(self, path):
        return self._sys(path)

    def write(self, path, value):
        if path.endswith("/unbind"):
            self.b.driver = None
            self.phy_driver_boot = None
        elif path.endswith("/bind"):
            self.b.driver = "spidev" if "spidev" in path else "adin1110"

    def exists(self, path):
        if path.endswith("spi0.0/driver"):
            return self.b.driver is not None
        if path == "/dev/spidev0.0":
            return self.b.driver == "spidev"
        if path in ("/sys/bus/mdio_bus/devices/spi0.0:01/driver", "/sys/bus/mdio_bus/devices/spi0.0:02/driver"):
            return self.b.driver == "adin1110"
        return path.startswith("/sys/bus/spi/devices/spi0.0")

    def listdir(self, path):
        if path.endswith("spi0.0/net"):
            return ["eth0", "eth1"] if self.b.driver == "adin1110" else []
        return []

    def realpath(self, path):
        if path.endswith("spi0.0/driver"):
            return "/sys/bus/spi/drivers/" + str(self.b.driver)
        if path.startswith("/sys/bus/mdio_bus/devices/"):
            return "/sys/bus/mdio_bus/drivers/" + (self.phy_driver_boot or self.phy_driver)
        return path
