"""shieldtest command line. Run `python3 -m shieldtest -h` from bringup/ (or install with pip -e)."""

import argparse
import json
import math
import os
import re
import socket
import sys

from . import report, runner, stages
from .runner import ManualStore, default_data_root, load_json

BOARD_RE = re.compile(r"^(\d{4}|NS-\d{2}|NS-REF)$")   # the four digits on the board's label; NS-xx: older ids

# Nominal answers for simulated dry runs (--sim --auto-answer): stage 0 readings and bench prompts
SIM_ANSWERS = {"Q2": "4", "Q3": "24.0", "Q4": "3.31", "Q5": "1.80", "Q6": "5.11", "Q14": "0.0",
               "Q11": "35", "Q12": "88", "S1_tp1_v": "1.80", "S1_tp2_v": "3.31",
               "S4_tp38_loaded_v": "5.05", "S2_room_t_c": "24.5"}


def sim_answer_fn(hw):
    def answer(key, prompt, kind):
        b = hw.sim
        if key == "S3_j8_plug_on":
            b.j8_plug = True
        elif key == "S3_j8_plug_off":
            b.j8_plug = False
        elif key in ("S6a_spotter_connected", "S6b_spotter_connected"):
            b.feed = "J9" if key.startswith("S6a") else "J10"
        elif key.endswith("_wired"):  # stages 7 / 8: bench power at a J9 again
            b.feed = "J9"
        elif key == "S5_overload_setup":
            b.payload_load = 22.0
        elif key == "S5_overload_restore":
            b.payload_load = 1000.0
        if kind == "yesno":
            return "yes"
        if kind == "action":
            return "done"
        return SIM_ANSWERS.get(key, "0")
    return answer


def sim_probe_values():
    out = {}
    for p in load_json("probe_points.json")["points"]:
        k = p["kind"]
        out[p["id"]] = SIM_ANSWERS.get(p["id"]) or {"not_short": "12k", "lt1": "0.3", "open": "OL",
                                                    "visual": "ok", "record": "0"}.get(k, "0")
    return out


def cmd_run(a):
    if not BOARD_RE.match(a.board) and not a.any_id:
        sys.exit("board id %r: use the four digits on the board's label, e.g. 0037, or NS-REF (or --any-id)" % a.board)
    from .hw import make_hw
    hw = make_hw(sim=a.sim)
    # A dry run keeps its own data root unless --data is given, so it never touches a real board's files
    data = a.data or (os.path.join(default_data_root(), "sim") if a.sim else default_data_root())
    answer_fn = None
    if a.auto_answer:
        if not a.sim:
            sys.exit("--auto-answer is for --sim dry runs only")
        answer_fn = sim_answer_fn(hw)
        store = ManualStore(os.path.join(data, a.board), sim=True)
        try:
            for k, v in sim_probe_values().items():
                store.put(k, v)
        except RuntimeError as e:
            sys.exit(str(e))
    if a.fitted and a.bare:
        sys.exit("--fitted (loads on the board) and --bare (nothing on the board) exclude each other")
    if (a.fitted or a.bare) and (a.detailed or a.overload):
        sys.exit("--fitted / --bare are for unattended runs: --detailed and --overload need a person at the bench")
    if a.fitted and a.sim:
        hw.sim.j8_plug = True
    opts = {"sim": a.sim, "detailed": a.detailed, "continue": a.cont, "peer": a.peer, "setup": a.setup,
            "motor_load": a.motor_load, "payload_ohms": a.payload_ohms, "overload": a.overload,
            "uart_loopback": a.uart_loopback, "no_qwiic": a.no_qwiic, "cable_m": a.cable_m, "fitted": a.fitted, "bare": a.bare, "power_bm1": a.power_bm1, "no_led": a.no_led, "wait_timeout": a.wait_timeout, "no_tty": a.no_tty,
            "host": socket.gethostname()}
    try:
        skip = [x for x in (a.skip or "").split(",") if x]
        bad = [x for x in skip if x not in stages.BY_ID]
        if bad:
            sys.exit("--skip %s: no such stage (ids %s; a setup is chosen with --setup, not skipped)"
                     % (",".join(bad), ",".join(stages.BY_ID)))
        chosen = [s for s in stages.select(a.first, a.last) if s.ID not in skip]
        status, _ = runner.run_board(a.board, chosen, hw, opts, data_root=data,
                                     answer_fn=answer_fn)
    finally:
        hw.close()
    sys.exit(0 if status == runner.PASS else 1)


def cmd_record(a):
    if a.source:  # a value from a tool (Q12 from the Spotter console): a stage 0 reading, a real number (QE PR #43)
        ids = [p["id"] for p in load_json("probe_points.json")["points"]]
        if a.key not in ids:
            sys.exit("--source: %s is not a stage 0 reading (%s)" % (a.key, ", ".join(ids)))
        try:
            v = runner.parse_number(a.value)
        except ValueError as e:
            sys.exit("--source: %s" % e)
        if not math.isfinite(v) or v < 0:
            sys.exit("--source: %s = %r is not a reading (want a finite number >= 0)" % (a.key, a.value))
    ManualStore(os.path.join(a.data or default_data_root(), a.board)).put(a.key, a.value, source=a.source)
    print("recorded %s %s = %s%s" % (a.board, a.key, a.value, " (source: %s)" % a.source if a.source else ""))


def cmd_pending(a):
    p = ManualStore(os.path.join(a.data or default_data_root(), a.board)).pending()
    print(json.dumps(p, indent=1) if p else "nothing pending")


def cmd_import_probe(a):
    with open(a.file) as f:
        d = json.load(f)
    if d.get("board") != a.board:
        sys.exit("file is for board %r, not %r" % (d.get("board"), a.board))
    store = ManualStore(os.path.join(a.data or default_data_root(), a.board))
    n = 0
    for k, v in d.get("values", {}).items():
        if str(v).strip() != "":
            store.put(k, v)
            n += 1
    print("imported %d readings for %s" % (n, a.board))


def cmd_report(a):
    data = a.data or default_data_root()
    csv_p, html_p = report.write(data, a.out or data)
    print("wrote %s\nwrote %s\nwrote %s" % (csv_p, html_p, os.path.join(a.out or data, "link_budget.csv")))


def cmd_leds(a):
    """Bring both ports up and make their LEDs show link and traffic, for use outside a test run."""
    from .hw import kdriver, linux, mii
    sh, m, bad = linux.Shell(), mii.Mii(), 0
    devs = kdriver.netdevs(sh)
    if not devs:
        sys.exit("no ADIN2111 ports: is the adin1110 driver bound? (dmesg | grep -i adin)")
    for port, ifn in sorted(devs.items()):
        name = {"p0": "BM1, D9", "p1": "BM2, D10"}.get(port, port)
        try:
            sh.run("ip link set %s up" % ifn, check=True)
            ok, note = mii.led1_ready(mii.led1_on(m, ifn)), ""
        except (OSError, linux.HwError) as e:
            ok, note = False, ": %s" % e
        bad += not ok
        print("%s (%s) LED %s%s" % (ifn, name, "on: lit with a link, blinks with traffic" if ok else "NOT set", note))
    sys.exit(1 if bad else 0)


def cmd_probe_page(a):
    from . import probepage
    out = a.out or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "probe.html")
    probepage.write(out)
    print("wrote " + out)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="shieldtest", description=__doc__)
    ap.add_argument("--data", help="data root (default $SHIELDTEST_DATA or ~/NereusData/nereus_Pi_shield_ADIN2111/bringup)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run stages on one board")
    r.add_argument("--board", required=True, help="the four digits on the board's label, e.g. 0037, or NS-REF")
    r.add_argument("--from", dest="first", default="0")
    r.add_argument("--to", dest="last", default="5")
    r.add_argument("--skip", help="comma-separated stage ids to leave out, e.g. 6")
    r.add_argument("--detailed", action="store_true", help="unit-1 bring-up: extra meter readings and checks")
    r.add_argument("--continue", dest="cont", action="store_true", help="keep going after a failed stage")
    r.add_argument("--sim", action="store_true", help="simulated board (no hardware)")
    r.add_argument("--auto-answer", action="store_true", help="with --sim: answer bench prompts with nominal values")
    r.add_argument("--peer", help="NS-REF host for stages 7-8, user@host")
    r.add_argument("--setup", choices=["a", "b"], default="a", help="wiring: stage 6 a = Spotter on J9, b = on J10; stages 7/8 see s7_ethernet.py")
    r.add_argument("--fitted", action="store_true",
                   help="unattended: 22 ohm on J7, 1 kohm on J5 and the J8 plug stay on; nobody is asked to fit them "
                        "(not with --detailed or --overload, which need a person)")
    r.add_argument("--bare", action="store_true",
                   help="unattended with nothing fitted: no loads, no J8 plug. Stages 3-5 run what needs no load and "
                        "record the rest not tested")
    r.add_argument("--power-bm1", action="store_true",
                   help="power comes in at BM1 (J10, a Spotter): the INA232 can't see that current, so its current "
                        "checks are recorded not tested and no stage has an over-current stop")
    r.add_argument("--cable-m", type=float, help="stage 11: length of the DUT-NS-REF cable, metres")
    r.add_argument("--no-led", action="store_true", help="stage 7: don't ask whether the port LED blinked")
    r.add_argument("--no-qwiic", action="store_true", help="stage 2: no BME280 on Qwiic J3, skip that check")
    r.add_argument("--motor-load", choices=["resistor", "motor"], default="resistor")
    r.add_argument("--payload-ohms", type=float, default=1000.0)
    r.add_argument("--overload", action="store_true", help="stage 5 payload current-limit test (first boards)")
    r.add_argument("--uart-loopback", action="store_true", help="stage 2 J15 TX-RX loopback (detailed)")
    r.add_argument("--wait-timeout", type=int, default=3600, help="seconds to wait for a bench answer")
    r.add_argument("--no-tty", action="store_true", help="never read answers from stdin")
    r.add_argument("--any-id", action="store_true")
    r.set_defaults(fn=cmd_run)

    s = sub.add_parser("record", help="record a bench reading or confirm an action")
    s.add_argument("--board", required=True)
    s.add_argument("--key", required=True)
    s.add_argument("--value", required=True)
    s.add_argument("--source", help="where the value came from when not typed off a meter, e.g. "
                                    "\"spotter console\" for Q12 (mA at the bus) read from the Spotter's power log")
    s.set_defaults(fn=cmd_record)

    s = sub.add_parser("pending", help="show what the runner is waiting for")
    s.add_argument("--board", required=True)
    s.set_defaults(fn=cmd_pending)

    s = sub.add_parser("import-probe", help="import a probe.html export (stage 0 readings)")
    s.add_argument("--board", required=True)
    s.add_argument("file")
    s.set_defaults(fn=cmd_import_probe)

    s = sub.add_parser("report", help="summary table across boards (CSV + HTML)")
    s.add_argument("--out")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("leds", help="port LEDs on: lit with a link, blinking with traffic (root; until the chip is reset)")
    s.set_defaults(fn=cmd_leds)

    s = sub.add_parser("probe-page", help="regenerate bringup/probe.html from the probe list")
    s.add_argument("--out")
    s.set_defaults(fn=cmd_probe_page)

    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
