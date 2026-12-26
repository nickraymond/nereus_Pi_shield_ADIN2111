"""Stage 0: check the probe readings typed at the bench (probe.html export or `shieldtest record`).

Nothing is measured by the Pi here: 0b (five voltages and the supply current at first power) happens before
the Pi is on the shield, 0c with it. Nick 2026-12-22: five test points at most per board, no ohm readings
to type; since the first board hit the supply limit (2026-12-26) probe.html asks for one look in ohms before power. The
100 mA supply limit at first power limits the damage of a short, which then shows as a rail out of range or
too much current (Q2); a J1 bridge draws nothing without the Pi, so Q14 (J1 pin 1 ~0 V) and a look at the J1
joints catch it. The stage gates the rest of the run.
"""

import math

from ..runner import NeedsInput, load_json, parse_number

ID = "0"
NAME = "Probe readings (manual)"

NOT_SHORT_OHM = 100.0
LT1_OHM = 1.0
OPEN_OHM = 100e3


def evaluate(point, raw):
    """(ok, value, lo, hi) for one probe point and its typed reading."""
    kind = point["kind"]
    if kind == "visual":
        ok = str(raw).strip().lower() in ("ok", "pass", "yes", "y", "good")
        return ok, str(raw), None, None
    v = parse_number(raw)
    if kind == "not_short":
        return v > NOT_SHORT_OHM, v, NOT_SHORT_OHM, None
    if kind == "lt1":
        return v < LT1_OHM, v, None, LT1_OHM
    if kind == "open":
        return v > OPEN_OHM, v, OPEN_OHM, None
    if kind == "range":
        return point["min"] <= v <= point["max"], v, point["min"], point["max"]
    if kind == "record":
        return not math.isnan(v), v, None, None
    raise ValueError("unknown probe kind %r" % kind)


def run(ctx):
    pts = load_json("probe_points.json")["points"]
    # Through get(), never load(): get() drops simulated readings in a real run (QE S12 R2-1)
    vals = {p["id"]: ctx.manual.get(p["id"]) for p in pts}
    missing = [i for i, v in vals.items() if v is None]
    if missing:
        raise NeedsInput("probe readings missing for %s: fill probe.html for %s and run "
                         "`shieldtest import-probe --board %s <export.json>`"
                         % (", ".join(missing), ctx.board, ctx.board))
    for p in pts:
        raw = vals[p["id"]]
        try:
            ok, v, lo, hi = evaluate(p, raw)
        except ValueError as e:
            ctx.check(p["id"], False, "unreadable %r: %s" % (raw, e))
            continue
        if p["kind"] == "visual":
            ctx.check(p["id"], ok, "%s: %s" % (p["to"], raw))
            continue
        unit = p.get("unit", "ohm")
        ctx.measure(p["id"], v, unit=unit, expect=(lo, hi), note="%s -> %s" % (p["from"], p["to"]))
