"""Stage 5: payload load switch (TPS26621, U11). PAYLOAD_EN = GPIO26 (high = on), ~PAYLOAD_FAULT = GPIO6.

Load on J5 (pad 1 VBUS_OUT, pad 2 GND): 1 kohm 1 W by default (`--payload-ohms`). The payload current
comes straight off VBUS, so the INA232 input step equals VBUS / R.
Overload (`--overload`, detailed runs on the first boards only): 22 ohm 25 W, bench limit 1.5 A, the stage
ceiling raised. TPS26621 limits at 6.636 / R34 = 0.73 A and retries on its own (~512 ms), so FAULT pulses.
~PAYLOAD_FAULT means "fault" only while the payload is on: the TPS26621 also pulls FLT low in shutdown and until its
FET is fully on (datasheet SLVSDT4 9.3.7), so it must read low when off and high once on.
With --bare nothing is on J5: the switch is turned on and off, the current step must be ~0, the load step is "not tested".
"""

from .. import pins
from ..runner import Abort
from .common import prepare

ID = "5"
NAME = "Payload load switch (TPS26621)"


def run(ctx):
    prepare(ctx)
    hw = ctx.hw
    ohms = float(ctx.opts.get("payload_ohms", 1000))
    ctx.fitted("S5_load_fitted", "the %g ohm payload resistor on J5 (pad 1 VBUS_OUT, pad 2 GND)" % ohms)

    hw.gpio.output(pins.PAYLOAD_EN, 0)
    ctx.sleep(0.3)
    _, a0 = ctx.avg_power(1.0)
    ctx.check("S5_fault_low_off", hw.gpio.input(pins.PAYLOAD_FAULT_N) == 0,
              "~PAYLOAD_FAULT with EN low: low = switch in shutdown (SLVSDT4 9.3.7)")
    hw.gpio.output(pins.PAYLOAD_EN, 1)
    t, vdip = fault_release(ctx)
    ctx.measure("S5_fault_release_ms", t * 1000 if t is not None else None, "ms",
                note="switch-on to ~PAYLOAD_FAULT high: the soft start set by C59")
    ctx.sleep(0.3)
    v1, a1 = ctx.avg_power(1.0)
    ctx.check("S5_fault_high_on", hw.gpio.input(pins.PAYLOAD_FAULT_N) == 1, "~PAYLOAD_FAULT with EN high")
    hw.gpio.output(pins.PAYLOAD_EN, 0)
    ctx.sleep(0.3)
    _, a2 = ctx.avg_power(1.0)
    expect_ma = v1 / ohms * 1000
    lim = ctx.limit("S5_on_delta_ma")
    tol = lim["tol_abs"] + expect_ma * lim["tol_rel"]
    if ctx.opts.get("bare"):
        ctx.measure("S5_bare_on_delta_ma", (a1 - a0) * 1000, "mA")
        ctx.not_tested("--bare: no load on J5", "S5_on_delta_ma")
    else:
        ctx.measure("S5_on_delta_ma", (a1 - a0) * 1000, "mA", expect=(expect_ma - tol, expect_ma + tol))
    ctx.measure("S5_off_delta_ma", (a2 - a0) * 1000, "mA")

    faults, vmin, slowest = 0, vdip, 0.0
    for _ in range(20):
        for level in (1, 0):
            hw.gpio.output(pins.PAYLOAD_EN, level)
            if level == 1:
                t, v = fault_release(ctx)
                vmin = min(vmin, v)
                if t is None:
                    faults += 1  # never came up
                    slowest = None
                elif slowest is not None:
                    slowest = max(slowest, t)
            for _ in range(5):
                ctx.sleep(0.05)
                if level == 1 and hw.gpio.input(pins.PAYLOAD_FAULT_N) == 0:
                    faults += 1  # after the soft start: a real fault
                vmin = min(vmin, hw.ina.bus_v())
    hw.gpio.output(pins.PAYLOAD_EN, 0)
    ctx.measure("S5_toggle_faults", faults, "count")
    ctx.measure("S5_fault_release_max_ms", slowest * 1000 if slowest is not None else None, "ms",
                note="slowest soft start of the 20 toggles")
    ctx.measure("S5_min_vbus_v", vmin, "V")

    if ctx.opts.get("overload"):
        overload(ctx)


def fault_release(ctx, timeout=0.5):
    """-> (seconds from switch-on until ~PAYLOAD_FAULT goes high, or None; lowest VBUS meanwhile). FLT stays low during the soft start:
    750 us + 573 us/nF x C59 (220 nF) = 127 ms (SLVSDT4 timing table); 135-143 ms measured on board 0037."""
    t0, vmin = ctx.now(), 99.0
    while ctx.now() - t0 < timeout:
        vmin = min(vmin, ctx.hw.ina.bus_v())
        if ctx.hw.gpio.input(pins.PAYLOAD_FAULT_N) == 1:
            return ctx.now() - t0, vmin
        ctx.sleep(0.005)
    return None, vmin


def overload(ctx):
    hw = ctx.hw
    ctx.ask("S5_overload_setup", "Overload test: set the bench supply limit to 1.5 A, swap the J5 load to "
            "22 ohm 25 W, motor off", "action")
    ctx.ceiling_a = ctx.limits["ceilings_a"]["5_overload"]
    hw.gpio.output(pins.PAYLOAD_EN, 1)
    try:
        peak, fault_seen = _overload_samples(ctx)
    except Abort as e:
        raise Abort("%s. RESTORE THE BENCH: J5 load back to 1 kohm (or off), supply limit back to 400 mA" % e)
    _, base = ctx.avg_power(0.5)
    ctx.measure("S5_overload_a", peak - base, "A", note="peak input step over 1.5 s with EN high")
    ctx.check("S5_overload_fault_seen", fault_seen, "~PAYLOAD_FAULT went low at least once")
    ctx.ask("S5_overload_restore", "Restore: J5 load back to 1 kohm (or off), bench limit back to 400 mA", "action")


def _overload_samples(ctx):
    hw = ctx.hw
    peak, fault_seen = 0.0, False
    try:
        for _ in range(30):
            ctx.sleep(0.05)
            peak = max(peak, hw.ina.current_a())
            fault_seen = fault_seen or hw.gpio.input(pins.PAYLOAD_FAULT_N) == 0
    finally:
        hw.gpio.output(pins.PAYLOAD_EN, 0)
        ctx.ceiling_a = ctx.limits["ceilings_a"]["5"]
    return peak, fault_seen
