"""Stage 3: ADC (ADS1115). AIN1 = POT_WIPER (J8), AIN0 = MOTOR_VISEN, ALERT/RDY -> GPIO4.

With --fitted (unattended) the J8 plug stays on: AIN1 open and the plug-removed check can't run, so they are
recorded "not tested" (never passed), and AIN1 is read with the plug only. With --bare it is the other way round.
"""

from .. import pins
from ..hw import ads1115 as ads_mod
from ..runner import NOT_TESTED
from .common import prepare

ID = "3"
NAME = "ADC (ADS1115)"


def run(ctx):
    prepare(ctx)
    hw, ads = ctx.hw, ctx.hw.ads

    want = ads_mod.config_word(1, 4.096, start=False)
    hw.i2c0.write_word(ads_mod.ADDR, ads_mod.REG_CONFIG, want)
    back = ads.read_config() & 0x7FFF
    ctx.check("S3_config_readback", back == want & 0x7FFF, "wrote 0x%04X read 0x%04X" % (want, back))

    fitted = ctx.opts.get("fitted")
    if fitted:
        ctx.record("S3_ain1_open_v", NOT_TESTED, note="--fitted: J8 plug stays on")
    else:
        ctx.measure("S3_ain1_open_v", ads.average(1, 4.096))
    ctx.measure("S3_ain0_idle_v", ads.average(0, 0.512))

    # ALERT/RDY as conversion-ready, single shot at 8 SPS (125 ms): high while converting, low when done
    ads.arm_ready_pin()
    ads.start_ready_conversion(ain=1, fsr=4.096)
    ctx.sleep(0.01)
    during = hw.gpio.input(pins.ADC_ALERT_N)
    ctx.sleep(0.25)
    after = hw.gpio.input(pins.ADC_ALERT_N)
    ads.restore_thresholds()
    hw.i2c0.write_word(ads_mod.ADDR, ads_mod.REG_CONFIG, ads_mod.config_word(1, 4.096, start=False))
    ctx.check("S3_alert_toggles", during == 1 and after == 0,
              "GPIO4 during conversion %d (want 1), after %d (want 0)" % (during, after))

    if ctx.opts.get("bare"):
        ctx.not_tested("--bare: no J8 plug", "S3_ain1_plug_v", "S3_j8_plug_removed")
        return
    ctx.fitted("S3_j8_plug_on", "the J8 test plug (pins 1-2 shorted: wiper to 3V3)")
    ctx.measure("S3_ain1_plug_v", ads.average(1, 4.096))
    if fitted:
        ctx.record("S3_j8_plug_removed", NOT_TESTED, note="--fitted: J8 plug stays on")
        return
    ctx.ask("S3_j8_plug_off", "Remove the J8 test plug", "action")
    v = ads.average(1, 4.096)
    ctx.check("S3_j8_plug_removed", v < 0.05, "AIN1 %.3f V after removal" % v)
