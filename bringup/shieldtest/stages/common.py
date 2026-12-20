"""Shared setup for stages 3 and later."""

from .s2_power import setup_monitor


def prepare(ctx):
    """INA232 configured and the power watch on; called at the start of each stage from 3 on."""
    setup_monitor(ctx)
    ctx.sleep(0.2)
