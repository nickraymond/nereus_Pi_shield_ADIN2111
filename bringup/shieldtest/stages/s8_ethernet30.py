"""Stage 8: Ethernet on 30 m of wound twisted pair: stage 7 again with the spool, plus the cable's drop."""

from . import s7_ethernet
from ..runner import parse_number

ID = "8"
PER_SETUP = True  # status saved as 8a / 8b
NAME = "Ethernet, 30 m wound cable"


def run(ctx):
    s7_ethernet.run(ctx, cable="30 m wound spool", prefix="S8")
    v = ctx.metrics.get("S8%s_vbus_v" % ctx.opts.get("setup", "a"))
    q3 = ctx.manual.get("Q3")
    if v is not None and q3 is not None:
        ctx.record("S8%s_vbus_drop_v" % ctx.opts.get("setup", "a"), parse_number(q3) - v, "V",
                   note="bench VBUS (Q3) minus the DUT's INA232 bus voltage")
