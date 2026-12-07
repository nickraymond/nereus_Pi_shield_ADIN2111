"""N6 + PS5520 power characterization (from ../ae3_power_char/analyze.py): label the INA3221 log by mode, stats, CSV with a mode column, plot.

Usage: uv run --with numpy --with matplotlib python analyze.py power_2026*.csv markers_*.txt
(two runs, part 1 and part 2, on the same Pi monotonic clock: pass both CSVs and both marker files)
"""
import csv, json, re, sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

srcs = sorted(a for a in sys.argv[1:] if a.endswith(".csv")); mks = sorted(a for a in sys.argv[1:] if a.endswith(".txt"))
src = ", ".join(srcs)
hdr = open(srcs[0]).readline().strip()
rows = [r for f in srcs for r in csv.DictReader(l for l in open(f) if not l.startswith("#"))]
ok = [r for r in rows if not r["error"]]
mono = np.array([float(r["mono_s"]) for r in ok])
mw = np.array([float(r["mw"]) for r in ok]); ma = np.array([float(r["ma"]) for r in ok])
v = np.array([float(r["bus_v"]) for r in ok])

marks, results, info = {}, {}, []
for line in (l for f in mks for l in open(f)):
    t, rest = line.split(" ", 1); t = float(t); rest = rest.strip()
    if rest.startswith("#P "):
        marks[rest.split()[-1]] = t
    elif rest.startswith("#R "):
        p = rest.split()
        results[p[2]] = dict(frames=int(p[4]), inferences=int(p[6]), detections=int(p[8]), seconds=float(p[10]),
                             fps=float(p[12]), inferences_per_s=float(p[14]), pi_mono_end=t)
    elif rest.startswith("#E "):
        info.append("capture error: " + rest)
    elif rest.startswith("#I "):
        info.append(rest[3:])

# Windows (Pi monotonic s). Awake modes: from their marker to the N6's end-of-mode report.
win = {"idle": (marks["idle"], marks["idle"] + 240.0)}
for tag in ("hd720", "hd720_inf", "fhd1080", "fhd1080_inf", "max2592", "max2592_inf"):
    win[tag] = (marks[tag], results[tag]["pi_mono_end"])
# Deep sleep: from 2 s after the deepsleep marker to 0.5 s before the wake (first sample > 100 mW after it).
ds0 = marks["deepsleep"] + 2.0
after = np.flatnonzero((mono > ds0 + 5) & (mw > 100))
wake = mono[after[0]] if len(after) else mono[-1]
win["deep_sleep"] = (ds0, wake - 0.5)

label = np.full(len(mono), "transition", dtype=object)
label[mono < marks["idle_warm"]] = "pre_run"
for name, (a, b) in win.items():
    label[(mono >= a) & (mono < b)] = name
for tag in ("idle", "hd720", "hd720_inf", "fhd1080", "fhd1080_inf", "max2592", "max2592_inf"):
    a, b = marks[tag + "_warm"], marks[tag]
    label[(mono >= a) & (mono < b)] = tag + "_warmup"
label[mono >= wake] = "after_wake"

t0 = mono[0]
with open("power_labeled.csv", "w", newline="") as f:
    f.write(hdr + "; t_s = s from log start; mode from N6 serial markers time-stamped on the Pi\n")
    w = csv.writer(f); w.writerow(["t_s", "mono_s", "wall_utc", "bus_v", "ma", "mw", "mode"])
    for r, l, t in zip(ok, label, mono):
        w.writerow([f"{t - t0:.4f}", r["mono_s"], r["wall_utc"], r["bus_v"], r["ma"], r["mw"], l])

def st(sel):
    return dict(n=int(sel.sum()), seconds=round(float(mono[sel][-1] - mono[sel][0]), 2),
                mw_mean=round(float(mw[sel].mean()), 2), mw_std=round(float(mw[sel].std()), 2),
                ma_mean=round(float(ma[sel].mean()), 3), ma_std=round(float(ma[sel].std()), 3),
                mw_p01=round(float(np.percentile(mw[sel], 1)), 1), mw_p99=round(float(np.percentile(mw[sel], 99)), 1),
                bus_v_mean=round(float(v[sel].mean()), 3))
order = ["deep_sleep", "idle", "hd720", "hd720_inf", "fhd1080", "fhd1080_inf", "max2592", "max2592_inf"]
stats = {m: st(label == m) for m in order}
stats["_board_results"] = results; stats["_board_info"] = info
stats["_source"] = dict(csv=src, rows=len(rows), read_errors=len(rows) - len(ok),
                        sample_dt_ms=round(float(np.median(np.diff(mono))) * 1000, 3), wake_after_sleep_s=round(float(wake - marks["deepsleep"]), 2))
json.dump(stats, open("stats.json", "w"), indent=1)
for m in order: print(m, stats[m])

col = dict(zip(order, ["#4c72b0", "#55a868", "#dd8452", "#c44e52", "#8172b3", "#937860", "#da8bc3", "#8c8c8c"]))
fig = plt.figure(figsize=(22, 9), constrained_layout=True)
gs = fig.add_gridspec(2, 8, height_ratios=[1.3, 1])
ax = fig.add_subplot(gs[0, :])
tt = mono - t0
ax.plot(tt, mw, lw=0.3, color="0.25")
for m in order:
    a, b = win[m]
    ax.axvspan(a - t0, b - t0, color=col[m], alpha=0.25, label=f"{m}: {stats[m]['mw_mean']:.0f} ± {stats[m]['mw_std']:.0f} mW")
ax.set_xlabel("time from log start (s)"); ax.set_ylabel("N6 5 V power (mW)")
ax.set_title("OpenMV N6 + PS5520 5 MP (RGB565 @30 fps: 1280x720, 1920x1080, 2592x1944; _inf = + YOLOv8n-192 on the NPU), INA3221 CH1, 5 ms samples")
ax.legend(loc="upper left", fontsize=9); ax.grid(alpha=0.3)
for i, m in enumerate(order):
    a, b = win[m]; mid = (a + b) / 2
    sel = (mono >= mid - 1) & (mono < mid + 1)
    z = fig.add_subplot(gs[1, i])
    z.plot(tt[sel], mw[sel], lw=0.7, color=col[m])
    z.axhline(stats[m]["mw_mean"], color="k", ls="--", lw=0.8)
    z.set_title(f"{m} (2 s zoom)\nmean {stats[m]['mw_mean']:.1f} mW, std {stats[m]['mw_std']:.1f}", fontsize=9)
    z.set_xlabel("s"); z.grid(alpha=0.3)
    if i == 0: z.set_ylabel("mW")
fig.savefig("n6_ps5520_power_modes.png", dpi=130)
