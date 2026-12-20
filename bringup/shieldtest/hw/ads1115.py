"""TI ADS1115 ADC (U13) on I2C0, ADDR -> GND through R50 -> address 0x48.

Registers: 0 conversion, 1 config, 2 Lo_thresh, 3 Hi_thresh (ADS1115 datasheet).
Board: AIN0 = MOTOR_VISEN (MP6550), AIN1 = POT_WIPER (J8 pin 2, R51 100k to GND, C67), AIN2/3 unused.
ALERT/RDY -> ~ADC_ALERT -> Pi GPIO4 (R49 10k to shield 3V3).
"""

import time

ADDR = 0x48
REG_CONV = 0
REG_CONFIG = 1
REG_LO = 2
REG_HI = 3

MUX_SINGLE = {0: 0b100, 1: 0b101, 2: 0b110, 3: 0b111}
PGA = {6.144: 0b000, 4.096: 0b001, 2.048: 0b010, 1.024: 0b011, 0.512: 0b100, 0.256: 0b101}
DR_8 = 0b000
DR_128 = 0b100
DR_SPS = {DR_8: 8, DR_128: 128}


def config_word(ain, fsr, dr=DR_128, comp_que=0b11, start=True):
    return ((1 if start else 0) << 15) | (MUX_SINGLE[ain] << 12) | (PGA[fsr] << 9) | (1 << 8) \
        | (dr << 5) | comp_que


class Ads1115:
    def __init__(self, i2c, addr=ADDR, sleep=time.sleep):
        self.i2c = i2c
        self.addr = addr
        self.sleep = sleep

    def read_config(self):
        return self.i2c.read_word(self.addr, REG_CONFIG)

    def single(self, ain, fsr, dr=DR_128):
        self.i2c.write_word(self.addr, REG_CONFIG, config_word(ain, fsr, dr))
        self.sleep(1.0 / DR_SPS[dr] + 0.003)
        for _ in range(50):
            if self.read_config() & 0x8000:  # OS = 1: conversion done
                break
            self.sleep(0.002)
        raw = self.i2c.read_word(self.addr, REG_CONV)
        if raw & 0x8000:
            raw -= 0x10000
        return raw * fsr / 32768.0

    def average(self, ain, fsr, n=8):
        return sum(self.single(ain, fsr) for _ in range(n)) / n

    def arm_ready_pin(self):
        """ALERT/RDY as conversion-ready: Hi_thresh MSB 1, Lo_thresh MSB 0, comparator enabled."""
        self.i2c.write_word(self.addr, REG_HI, 0x8000)
        self.i2c.write_word(self.addr, REG_LO, 0x0000)

    def start_ready_conversion(self, ain=1, fsr=4.096):
        self.i2c.write_word(self.addr, REG_CONFIG, config_word(ain, fsr, DR_8, comp_que=0b00))

    def restore_thresholds(self):
        self.i2c.write_word(self.addr, REG_LO, 0x8000)
        self.i2c.write_word(self.addr, REG_HI, 0x7FFF)
