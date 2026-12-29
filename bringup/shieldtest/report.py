"""One table across boards: <data>/summary.csv and summary.html.

One row per board (from <board>/latest.json): each stage's status, then the key metrics. Golden values
= median of the first 3 boards (real, not simulated, not NS-REF) to pass stages 0-5, using the values
recorded at that first pass; once they exist, a
metric outside golden +/- golden_tol (limits.json) is flagged, even if inside its pass limits.
"""

import csv
import glob
import html
import json
import os
import statistics

from .runner import limit_base, load_json
from .stages.s11_linkbudget import CSV_COLS as LB_COLS

STAGES = ["0", "1", "2", "3", "4", "5", "6a", "6b", "7a", "7b", "8a", "8b", "9", "10", "11a", "11b", "12"]  # 6-8 per setup
GOLDEN_STAGES = ["0", "1", "2", "3", "4", "5"]
EXTRA = ["Q2", "Q4", "Q5", "Q6", "Q12"]


def _boards(data_root):
    out = []
    for p in sorted(glob.glob(os.path.join(data_root, "*", "latest.json"))):
        with open(p) as f:
            out.append(json.load(f))
    return out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def golden(boards, limits):
    good = sorted((b for b in boards if b.get("first_pass_0_5") and b["board"] != "NS-REF"),
                  key=lambda b: b["first_pass_0_5"])[:3]
    if len(good) < 3:
        return {}, [b["board"] for b in good]
    g = {}
    keys = [k for k, v in limits.items() if isinstance(v, dict) and "golden_tol" in v]
    for k in keys:
        vals = [_num(b.get("golden_metrics", b["metrics"]).get(k)) for b in good]
        vals = [v for v in vals if v is not None]
        if len(vals) == 3:
            g[k] = statistics.median(vals)
    return g, [b["board"] for b in good]


def _metric_keys(boards, limits):
    keys = list(EXTRA)
    for k, v in limits.items():
        if isinstance(v, dict) and ("golden_tol" in v) and k not in keys:
            keys.append(k)
    seen = set(keys)
    for b in boards:  # stage 6/7/8 setup keys (S6a_, S7a_, S8b_ ...) that map onto golden limits
        for k in sorted(b.get("metrics", {})):
            base = limit_base(k)
            if base and base in limits and "golden_tol" in limits[base] and k not in seen:
                keys.append(k)
                seen.add(k)
    return keys


def write(data_root, out_dir):
    limits = load_json("limits.json")
    boards = _boards(data_root)
    gold, gold_boards = golden(boards, limits)
    keys = _metric_keys(boards, limits)
    rows = []
    for b in sorted(boards, key=lambda b: b["board"]):
        row = {"board": b["board"], "updated": b.get("updated", ""),
               "sim": any(s.get("sim") for s in b["stages"].values())}
        for s in STAGES:
            row["stage_" + s] = b["stages"].get(s, {}).get("status", "")
        flags = []
        for k in keys:
            v = b["metrics"].get(k)
            row[k] = v
            base = k if k in limits else (limit_base(k) or k)
            if base in gold and _num(v) is not None:
                tol = limits[base]["golden_tol"] * abs(gold[base])
                if abs(_num(v) - gold[base]) > tol:
                    flags.append(k)
        row["not_tested"] = " ".join(k for st in sorted(b["stages"]) for k in b["stages"][st].get("untested", []))
        row["golden_flags"] = " ".join(flags)
        rows.append(row)

    os.makedirs(out_dir, exist_ok=True)
    cols = ["board", "updated", "sim"] + ["stage_" + s for s in STAGES] + ["not_tested"] + keys + ["golden_flags"]
    csv_p = os.path.join(out_dir, "summary.csv")
    with open(csv_p, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    lb_rows = link_budget_rows(data_root)
    lb_p = os.path.join(out_dir, "link_budget.csv")
    with open(lb_p, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LB_COLS)
        w.writeheader()
        for r in lb_rows:
            w.writerow({k: r.get(k, "") for k in LB_COLS})
    html_p = os.path.join(out_dir, "summary.html")
    with open(html_p, "w") as f:
        f.write(_html(rows, cols, keys, gold, gold_boards).replace("</body>", _lb_html(lb_rows) + "</body>"))
    return csv_p, html_p


def link_budget_rows(data_root):
    """Every board's stage 11 runs (<board>/link_budget.csv), sorted by board, port, cable length."""
    rows = []
    for p in sorted(glob.glob(os.path.join(data_root, "*", "link_budget.csv"))):
        with open(p, newline="") as f:
            rows.extend(csv.DictReader(f))
    return sorted(rows, key=lambda r: (r["board"], r["port"], _num(r["cable_m"]) or 0, r["at"]))


def _lb_html(rows):
    if not rows:
        return ""
    head = "".join("<th>%s</th>" % html.escape(c) for c in LB_COLS)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % html.escape(str(r.get(c, ""))) for c in LB_COLS)
                   for r in rows)
    return ("<h2>Link budget (stage 11): speed against cable length; 10BASE-T1L line rate 10 Mbit/s; UDP from the board to NS-REF only</h2>"
            "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (head, body))


def _cell(v):
    if isinstance(v, float):
        return "%.4g" % v
    return "" if v is None else str(v)


def _html(rows, cols, keys, gold, gold_boards):
    st_class = {"PASS": "p", "FAIL": "f", "ERROR": "f", "ABORT": "f", "NEEDS_INPUT": "w", "SKIP": "s"}
    head = "".join("<th>%s</th>" % html.escape(c.replace("stage_", "S")) for c in cols)
    body = []
    for r in rows:
        flags = set(r["golden_flags"].split())
        tds = []
        for c in cols:
            v = r.get(c)
            cls = st_class.get(v, "") if c.startswith("stage_") else ("g" if c in flags else "")
            tds.append('<td class="%s">%s</td>' % (cls, html.escape(_cell(v))))
        body.append("<tr>%s</tr>" % "".join(tds))
    gold_row = "<tr class='gold'><td>golden</td><td>%s</td>%s%s<td></td></tr>" % (
        html.escape(", ".join(gold_boards)) if gold else "needs 3 passing boards",
        "<td></td>" * (2 + len(STAGES)),
        "".join("<td>%s</td>" % _cell(gold.get(k if k in gold else limit_base(k))) for k in keys))
    return """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Shield bring-up summary</title>
<style>
body{font:13px -apple-system,Segoe UI,sans-serif;margin:16px;color:#1d1d1f}
table{border-collapse:collapse}th,td{border:1px solid #d0d0d5;padding:3px 6px;white-space:nowrap}
th{background:#f2f2f5;position:sticky;top:0;font-weight:600}
td.p{background:#dff3e4}td.f{background:#f8d7d7;font-weight:600}td.w{background:#fff1c9}td.s{color:#888}
td.g{outline:2px solid #c77700}tr.gold td{background:#f6f0ff;font-style:italic}
</style></head><body><h1>Shield bring-up summary</h1>
<p>Green pass, red fail, yellow waiting on bench input, grey skipped. An orange outline marks a value
outside golden &plusmn; tolerance (limits.json golden_tol).</p>
<table><thead><tr>%s</tr></thead><tbody>%s%s</tbody></table></body></html>
""" % (head, "".join(body), gold_row)
