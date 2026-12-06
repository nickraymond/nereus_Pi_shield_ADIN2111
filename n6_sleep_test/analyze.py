"""Segment the N6 deep-sleep run into sleep / active, stats + plot.

Usage: uv run --with numpy --with matplotlib python analyze.py power_*.csv reset_wall.txt
"""
import csv, json, sys
from datetime import datetime, timezone
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

src, reset_file = sys.argv[1], sys.argv[2]
rows = [r for r in csv.DictReader(l for l in open(src) if not l.startswith("#"))]
ok = [r for r in rows if not r["error"]]
errs = len(rows) - len(ok)
mono = np.array([float(r["mono_s"]) for r in ok])
wall = np.array([datetime.fromisoformat(r["wall_utc"]).timestamp() for r in ok])
mw = np.array([float(r["mw"]) for r in ok])
ma = np.array([float(r["ma"]) for r in ok])
day = datetime.fromisoformat(ok[0]["wall_utc"]).date().isoformat()
reset_wall = datetime.fromisoformat(f"{day}T{open(reset_file).read().strip()[:15]}+00:00").timestamp()
t = mono - mono[0]
t_reset = float(np.interp(reset_wall, wall, t))
dt = np.median(np.diff(mono))

# Threshold: midpoint between the low cluster (sleep) and the high cluster (awake).
lo = np.median(mw[mw < np.percentile(mw, 5) + 50])
hi = np.median(mw[mw > 200])
thr = (lo + hi) / 2
state = mw < thr  # True = sleep
# Merge glitches: a run shorter than 30 ms takes its neighbors' state.
edges = np.flatnonzero(np.diff(state.astype(int))) + 1
bounds = np.r_[0, edges, len(state)]
for a, b in zip(bounds[:-1], bounds[1:]):
    if (t[b - 1] - t[a]) < 0.03 and a > 0:
        state[a:b] = state[a - 1]
edges = np.flatnonzero(np.diff(state.astype(int))) + 1
bounds = np.r_[0, edges, len(state)]
segs = [(bool(state[a]), t[a], t[b - 1] + dt, a, b) for a, b in zip(bounds[:-1], bounds[1:])]

sleeps = [s for s in segs if s[0] and s[1] > t_reset and s[2] - s[1] > 1.0]  # drop the reset blip
cycles = []
prev_end = t_reset
for s in sleeps:
    cycles.append({"active_t0": prev_end, "active_t1": s[1], "sleep_t0": s[1], "sleep_t1": s[2]})
    prev_end = s[2]

GUARD = 0.05
def mask_between(t0, t1):
    return (t >= t0 + GUARD) & (t <= t1 - GUARD)

act_mask = np.zeros_like(state)
slp_mask = np.zeros_like(state)
for c in cycles:
    act_mask |= mask_between(c["active_t0"], c["active_t1"])
    slp_mask |= mask_between(c["sleep_t0"], c["sleep_t1"])
    sel = (t >= c["active_t0"]) & (t < c["sleep_t1"])
    c["energy_mJ"] = float(np.sum(mw[sel]) * dt)
    c["active_s"] = c["active_t1"] - c["active_t0"]
    c["sleep_s"] = c["sleep_t1"] - c["sleep_t0"]
    a = mask_between(c["active_t0"], c["active_t1"])
    c["active_energy_mJ"] = float(np.sum(mw[(t >= c["active_t0"]) & (t < c["active_t1"])]) * dt)

def stats(m):
    return {"n": int(m.sum()), "mw_mean": float(mw[m].mean()), "mw_std": float(mw[m].std(ddof=1)),
            "ma_mean": float(ma[m].mean()), "ma_std": float(ma[m].std(ddof=1))}

# cycle 1 starts at the reset (warm boot), cycles 2.. start from deep-sleep wake (cold boot)
c2 = cycles[1:]
def sleep_guard(g):
    m = np.zeros(len(t), bool)
    for c in cycles:
        m |= (t >= c["sleep_t0"] + g) & (t <= c["sleep_t1"] - g)
    return stats(m)

res = {
    "sleep_guard_200ms": sleep_guard(0.2),
    "source": src, "rows": len(rows), "read_errors": errs, "sample_dt_ms": dt * 1000,
    "threshold_mw": thr, "cycles_detected": len(cycles),
    "sleep": stats(slp_mask.astype(bool)), "active": stats(act_mask.astype(bool)),
    "active_s_mean": float(np.mean([c["active_s"] for c in c2])),
    "active_s_std": float(np.std([c["active_s"] for c in c2], ddof=1)),
    "sleep_s_mean": float(np.mean([c["sleep_s"] for c in cycles])),
    "sleep_s_std": float(np.std([c["sleep_s"] for c in cycles], ddof=1)),
    "energy_per_cycle_mJ_mean": float(np.mean([c["energy_mJ"] for c in c2])),
    "energy_per_cycle_mJ_std": float(np.std([c["energy_mJ"] for c in c2], ddof=1)),
    "active_energy_mJ_mean": float(np.mean([c["active_energy_mJ"] for c in c2])),
    "cycle1_active_s": cycles[0]["active_s"] if cycles else None,
    "_sleep_level_counts": {f"{v:.2f} mA": int(n) for v, n in zip(*np.unique(ma[slp_mask.astype(bool)], return_counts=True))},
}
json.dump({"summary": res, "cycles": cycles}, open("stats.json", "w"), indent=1)
print(json.dumps(res, indent=1))

def shade(ax, x0, x1):
    for c in cycles:
        ax.axvspan(c["active_t0"], c["active_t1"], color="#f4a261", alpha=0.25, lw=0)
        ax.axvspan(c["sleep_t0"], c["sleep_t1"], color="#2a9d8f", alpha=0.15, lw=0)
    ax.set_xlim(x0, x1)

fig, axs = plt.subplots(2, 1, figsize=(13, 8))
ax = axs[0]
ax.plot(t, mw, lw=0.5, color="#264653")
shade(ax, max(0, t_reset - 5), t[-1])
ax.axvline(t_reset, color="k", ls="--", lw=0.8)
ax.text(t_reset, ax.get_ylim()[1] * 0.95, " reset", fontsize=8)
ax.set_ylabel("N6 5 V power (mW)")
ax.set_title(f"OpenMV N6 bare board: {len(cycles)} wake→QVGA snapshot→deepsleep(5 s) cycles, INA3221 CH1, "
             f"~{1/dt:.0f} Hz poll  (orange = active, teal = deep sleep)")
z0 = cycles[5]["active_t0"] - 1 if len(cycles) > 8 else t_reset
z1 = cycles[7]["sleep_t1"] + 1 if len(cycles) > 8 else t[-1]
ax2 = axs[1]
ax2.plot(t, mw, lw=0.8, color="#264653", marker=".", ms=1.5)
shade(ax2, z0, z1)
ax2.axhline(thr, color="gray", ls=":", lw=0.8)
ax2.text(z0, thr, f" threshold {thr:.0f} mW", fontsize=8, va="bottom")
ax2.set_xlabel("time since logger start (s)")
ax2.set_ylabel("mW")
ax2.set_title("zoom: cycles 6–8")
s, a = res["sleep"], res["active"]
fig.text(0.01, 0.005, f"deep sleep {s['mw_mean']:.1f} ± {s['mw_std']:.1f} mW   |   active {a['mw_mean']:.0f} ± "
         f"{a['mw_std']:.0f} mW   |   active {res['active_s_mean']:.2f} ± {res['active_s_std']:.2f} s/cycle   |   "
         f"{res['energy_per_cycle_mJ_mean']:.0f} mJ/cycle   (raw INA3221, 0.8 mA LSB, mW not validated)", fontsize=9)
fig.tight_layout(rect=(0, 0.03, 1, 1))
fig.savefig("n6_deepsleep_timeseries.png", dpi=150)
