"""Stage 4: motor driver (MP6550, U12), load on J7: 22 ohm >= 2 W (default) or a small 5 V motor.

IN1 = GPIO13 (PWM1), IN2 = GPIO18 (PWM0), nSLEEP_HB = GPIO5. VM = 5V_PI. VISEN -> ADS1115 AIN0.
MP6550 truth table: IN1 H / IN2 L forward, L/H reverse, H/H brake, L/L coast.
VISEN = I x 100 uA/A x R48 (4.02 kohm) = 0.402 V/A; trip at VISEN 0.5 V (~1.24 A), auto-retry.
With a motor (`--motor-load motor`) the currents are recorded, not checked.
With --bare nothing is on J7: the bridge is driven both ways and must show no load current; every check that needs
the load is recorded "not tested".
"""

from .. import pins
from ..runner import parse_number
from .common import prepare

ID = "4"
NAME = "Motor driver (MP6550)"
PWM_HZ = 20000
SETTLE_S = 0.3


def _drive(ctx, d1, d2):
    ctx.hw.pwm.set(pins.PWM_CHANNEL_IN1, PWM_HZ, d1)
    ctx.hw.pwm.set(pins.PWM_CHANNEL_IN2, PWM_HZ, d2)
    ctx.sleep(SETTLE_S)


def run(ctx):
    prepare(ctx)
    hw = ctx.hw
    resistor = ctx.opts.get("motor_load", "resistor") == "resistor"
    ctx.fitted("S4_load_fitted", "the %s on J7 (pins 1-2 OUT1, 3-4 OUT2)"
               % ("22 ohm >= 2 W resistor" if resistor else "motor"))

    hw.gpio.output(pins.MOTOR_NSLEEP, 0)
    _drive(ctx, 0.0, 0.0)
    _, base_a = ctx.avg_power(1.0)
    ctx.record("S4_base_ma", base_a * 1000, "mA")
    ctx.measure("S4_visen_sleep_v", ctx.hw.ads.average(0, 0.512), expect=(None, 0.005))

    hw.gpio.output(pins.MOTOR_NSLEEP, 1)
    ctx.sleep(0.01)  # wake-up ~200 us
    v_awake = ctx.hw.ads.average(0, 0.512)
    ctx.measure("S4_visen_awake_v", v_awake, "V", note="awake, outputs off: the current sense's own offset")
    if ctx.opts.get("bare"):
        bare(ctx, base_a, v_awake)
        return

    def visen():
        return ctx.hw.ads.average(0, 0.512)

    def check(key, v, unit="V"):
        (ctx.measure if resistor else ctx.record)(key, v, unit)

    _drive(ctx, 1.0, 0.0)
    v_fwd = visen()
    _, a_fwd = ctx.avg_power(1.0)
    check("S4_visen_fwd_v", v_fwd)
    check("S4_input_delta_ma", (a_fwd - base_a) * 1000, "mA")
    if ctx.opts.get("detailed"):
        v = ctx.ask("S4_tp38_loaded_v", "Meter: TP38 5V_PI to GND with the motor load on, volts", "value")
        ctx.measure("S4_tp38_loaded_v", parse_number(v), "V")

    _drive(ctx, 0.0, 1.0)
    check("S4_visen_rev_v", visen())
    _drive(ctx, 1.0, 1.0)
    check("S4_visen_brake_v", visen() - v_awake)  # above the awake level
    _drive(ctx, 0.0, 0.0)
    check("S4_visen_coast_v", visen() - v_awake)

    duty = {}
    for d in (0.25, 0.5, 0.75):
        _drive(ctx, d, 0.0)
        duty[d] = visen()
        ctx.record("S4_visen_pwm%d_v" % int(d * 100), duty[d], "V")
    _drive(ctx, 0.0, 0.0)
    hw.gpio.output(pins.MOTOR_NSLEEP, 0)
    ratio = duty[0.5] / v_fwd if v_fwd > 0 else 0.0
    check("S4_pwm50_ratio", ratio, "")
    if resistor:
        ctx.check("S4_pwm_monotonic", duty[0.25] < duty[0.5] < duty[0.75] <= v_fwd * 1.05,
                  "VISEN at 25/50/75 %%: %.4f %.4f %.4f V" % (duty[0.25], duty[0.5], duty[0.75]))

    rc, up = hw.sh.run("cat /proc/uptime")
    ctx.record("S4_uptime_s", float(up.split()[0]) if rc == 0 else -1, "s",
               note="the runner is still running, so the Pi did not reset under load")


def bare(ctx, base_a, v_awake):
    """No load on J7: VISEN must stay at its awake level in each direction (a shorted output or bridge would show) and the input
    current barely moves. It does not prove that the outputs drive: that needs the load or a meter."""
    for d1, d2, name in ((1.0, 0.0, "fwd"), (0.0, 1.0, "rev")):
        _drive(ctx, d1, d2)
        ctx.measure("S4_bare_visen_%s_v" % name, ctx.hw.ads.average(0, 0.512) - v_awake,
                    note="above the awake level")
        _, a = ctx.avg_power(1.0)
        ctx.measure("S4_bare_delta_%s_ma" % name, (a - base_a) * 1000, "mA")
    _drive(ctx, 0.0, 0.0)
    ctx.hw.gpio.output(pins.MOTOR_NSLEEP, 0)
    ctx.not_tested("--bare: no load on J7", "S4_visen_fwd_v", "S4_input_delta_ma", "S4_visen_rev_v", "S4_visen_brake_v",
                   "S4_visen_coast_v", "S4_pwm50_ratio", "S4_pwm_monotonic")
