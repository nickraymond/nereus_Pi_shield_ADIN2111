"""Stage 11: link budget, speed against cable length (Nick 2026-12-26: "quantify the speed test not just the errors
for the different cable lengths to see what the true link budget is").

Same wiring and NS-REF peer as stage 7 (`--setup a` tests DUT port 1 / BM1 / J10, `b` port 2 / BM2 / J9), on any
cable: `--cable-m` gives its length. One run per port and cable. Each run measures, and records without a pass
limit (the limits come from unit 1's table, DoD row 13):
  ping round trip (1000 pings), TCP each way (30 s), the highest UDP rate from the DUT to NS-REF (one way;
  10 s steps from 9.5 Mbit/s down) that loses <= 0.1 % and arrives at >= 95 % of the rate offered, TCP
  retransmits, SQI and link errors.
The UDP rate saved is the one NS-REF received (end.sum_received), never the one asked for: a slow link can hold
iperf3 back without losing a packet (QE S12 PR51 #1). The stage fails if no UDP step is accepted, or if a ping or
TCP value is missing, since an empty row is not a result. Each run appends one row to <board>/link_budget.csv; `shieldtest report` gathers every board's rows into one table.
10BASE-T1L signals at 10 Mbit/s, so 10 is the ceiling; Ethernet, IPv6 and TCP headers take several percent of it.

Why NS-REF and not a loop from BM1 to BM2 on the same board: see bringup/GETTING_STARTED.md, "Link budget".
"""

import csv
import os

from . import net, s7_ethernet
from .common import prepare
from ..runner import now_iso

ID = "11"
NAME = "Link budget (speed vs cable length)"
PER_SETUP = True
PREFIX = "S11"
TCP_S = 30
UDP_S = 10
UDP_RATES = (9.5, 9.0, 8.5, 8.0, 7.0, 6.0, 5.0, 4.0, 3.0, 2.0)  # Mbit/s offered, highest first
UDP_LOSS_MAX = 0.1  # %
UDP_MIN_FRACTION = 0.95  # received / offered for a step to count
CSV_COLS = ["at", "board", "sim", "setup", "port", "cable_m", "ping_rtt_ms", "ping_loss_pct", "tcp_tx_mbps",
            "tcp_rx_mbps", "tcp_retransmits", "udp_tx_offered_mbps", "udp_tx_max_mbps", "udp_loss_pct_at_max", "sqi",
            "link_errors"]


def run(ctx):
    prepare(ctx)
    cable_m = ctx.opts.get("cable_m")
    if cable_m is None:
        raise ValueError("stage 11 needs --cable-m: the length of the cable between the DUT and NS-REF, in metres")
    got = s7_ethernet.connect(ctx, "%g m cable" % cable_m, PREFIX)
    if got is None:
        return
    p, port, ifn, target = got
    row = {"at": now_iso(), "board": ctx.board, "sim": bool(ctx.opts.get("sim")), "setup": ctx.opts.get("setup", "a"),
           "port": {net.PORT1: "BM1 (J10)", net.PORT2: "BM2 (J9)"}[port], "cable_m": cable_m}
    ctx.record(p + "cable_m", cable_m, "m")

    _, out = ctx.run_watched("ping -6 -c 1000 -i 0.01 -q %s" % target, timeout=60)
    row["ping_loss_pct"], row["ping_rtt_ms"] = net.parse_ping(out)

    net.peer_run(ctx, "pkill -x iperf3; iperf3 -s -D")
    ctx.sleep(1.0)
    _, tx = ctx.run_watched("iperf3 -J -t %d -c %s" % (TCP_S, target), timeout=TCP_S + 30)
    _, rx = ctx.run_watched("iperf3 -J -R -t %d -c %s" % (TCP_S, target), timeout=TCP_S + 30)
    jt, jr = net.iperf_json(tx), net.iperf_json(rx)
    row["tcp_tx_mbps"] = s7_ethernet._mbps(jt, "sum_received")
    row["tcp_rx_mbps"] = s7_ethernet._mbps(jr, "sum_received")
    row["tcp_retransmits"] = jt.get("end", {}).get("sum_sent", {}).get("retransmits")
    ctx.log.artifact("%s_iperf_tx.json" % p.rstrip("_"), tx)
    ctx.log.artifact("%s_iperf_rx.json" % p.rstrip("_"), rx)

    row["udp_tx_offered_mbps"] = row["udp_tx_max_mbps"] = row["udp_loss_pct_at_max"] = None
    for rate in UDP_RATES:
        _, u = ctx.run_watched("iperf3 -J -u -b %gM -t %d -c %s" % (rate, UDP_S, target), timeout=UDP_S + 30)
        ctx.log.artifact("%s_iperf_udp_%gM.json" % (p.rstrip("_"), rate), u)
        ju = net.iperf_json(u)
        loss = ju.get("end", {}).get("sum", {}).get("lost_percent")
        got = s7_ethernet._mbps(ju, "sum_received")  # what NS-REF received; None if iperf3 doesn't report it
        ctx.log.event(event="udp_step", offered_mbps=rate, received_mbps=got, lost_percent=loss)
        if loss is not None and loss <= UDP_LOSS_MAX and got is not None and got >= UDP_MIN_FRACTION * rate:
            row["udp_tx_offered_mbps"], row["udp_tx_max_mbps"], row["udp_loss_pct_at_max"] = rate, round(got, 3), loss
            break
    net.peer_run(ctx, "pkill -x iperf3")

    _, st = ctx.hw.sh.run("ip -s link show dev %s" % ifn)
    row["link_errors"] = net.parse_link_errors(st)
    _, eth = ctx.hw.sh.run("ethtool %s" % ifn)
    row["sqi"] = net.parse_sqi(eth)
    units = {"ping_rtt_ms": "ms", "ping_loss_pct": "%", "tcp_tx_mbps": "Mbit/s", "tcp_rx_mbps": "Mbit/s",
             "udp_tx_offered_mbps": "Mbit/s", "udp_tx_max_mbps": "Mbit/s", "udp_loss_pct_at_max": "%", "sqi": "/7", "link_errors": "count"}
    for k in CSV_COLS[6:]:
        ctx.record(p + k, row[k], units.get(k, ""))
    found = row["udp_tx_max_mbps"] is not None
    ctx.check(p + "udp_rate_found", found, "%g Mbit/s received of %g offered, %s %% loss" % (
        row["udp_tx_max_mbps"], row["udp_tx_offered_mbps"], row["udp_loss_pct_at_max"]) if found else
        "no UDP rate down to %g Mbit/s kept loss <= %g %% and arrived at >= %d %% of the rate offered "
        "(iperf3 JSON with end.sum_received needed)" % (UDP_RATES[-1], UDP_LOSS_MAX, UDP_MIN_FRACTION * 100))
    missing = [k for k in ("ping_rtt_ms", "tcp_tx_mbps", "tcp_rx_mbps") if row[k] is None]
    ctx.check(p + "results_complete", not missing, "missing: %s (see the iperf3 / ping output in the log)"
              % ", ".join(missing) if missing else "ping and TCP both ways measured")
    _append(ctx.board_dir, row)


def _append(board_dir, row):
    path = os.path.join(board_dir, "link_budget.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLS)
        if new:
            w.writeheader()
        w.writerow(row)
