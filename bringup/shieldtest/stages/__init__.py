"""Stages in run order. Each module has ID, NAME and run(ctx)."""

from . import (s0_probe, s1_spi, s2_power, s3_adc, s4_motor, s5_payload, s6_bmbus, s7_ethernet,
               s8_ethernet30, s9_camera, s10_spotter, s11_linkbudget, s12_loopback)

ALL = [s0_probe, s1_spi, s2_power, s3_adc, s4_motor, s5_payload, s6_bmbus, s7_ethernet, s8_ethernet30,
       s9_camera, s10_spotter, s11_linkbudget, s12_loopback]
BY_ID = {s.ID: s for s in ALL}


def select(first, last):
    ids = [s.ID for s in ALL]
    i, j = ids.index(str(first)), ids.index(str(last))
    return ALL[i:j + 1]
