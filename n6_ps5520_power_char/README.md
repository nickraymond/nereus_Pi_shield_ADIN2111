# OpenMV N6 + PS5520 (5 MP) power characterization: HD, Full HD and 2592x1944 at 30 fps, with and without inference (2026-12-06)

Same rig and method as [../n6_power_char](../n6_power_char/README.md) (the same N6 with the 1 MP PAG7936) and
[../ae3_power_char](../ae3_power_char/README.md). Comparison of all three: [../power_comparison.md](../power_comparison.md).

Board: the same N6 as the PAG7936 run (machine.unique_id 020023000450433547373200, firmware v1.28.0-49 2026-07-02). Nick fitted the
PS5520 module, and `csi.CSI().cid()` read **0x5520** (`csi.devices()` = [0x5520, 0x50F7 SOFTCSI]) before the run. Power came from the
INA3221 on I2C bus 1 @0x40, CH1 = the N6's 5 V USB supply, read every 5 ms: 480,000 samples, 0 read errors. The run went from 4:02 to 4:40 PM PT.

| Mode | Video (RGB565) | Achieved fps | Inferences/s | Mean mW | Std mW | Mean mA @ 5 V | Std mA |
|---|---|---:|---:|---:|---:|---:|---:|
| Deep sleep (`machine.deepsleep(300000)`) | – | – | – | **14.6** | 2.7 | 2.83 | 0.52 |
| Idle (camera shut down, `time.sleep_ms(100)` loop) | – | – | – | **524** | 5.2 | 102.2 | 1.0 |
| HD video | 1280x720 | 29.34 | – | **874** | 15 | 171.1 | 2.9 |
| HD video + YOLOv8n | 1280x720 | 29.34 | 29.34 (every frame) | **1018** | 146 | 199.5 | 28.9 |
| Full HD video | 1920x1080 | 29.34 | – | **893** | 24 | 174.9 | 4.8 |
| Full HD video + YOLOv8n | 1920x1080 | 29.34 | 29.34 (every frame) | **1035** | 136 | 202.9 | 26.9 |
| Max-res video (5 MP) | 2592x1944 | 29.34 | – | **923** | 16 | 180.7 | 3.1 |
| Max-res video + YOLOv8n | 2592x1944 | 20.72 | 20.72 | **1027** | 129 | 201.4 | 25.6 |

Each window is 240 s after a 20 s warm-up (deep sleep: 298 s). Bus voltage was 5.10–5.15 V.

## What the N6 + PS5520 can do

- **Sizes and formats (probe.txt).** RGB565 works at 1280x720, 1280x960, 1920x1080, 2560x1440 and 2592x1944. The sensor holds
  29.3 fps at every size (the driver caps at 30). YUV422 and JPEG pixformats were refused at every size ("Sensor control failed"),
  so everything here is RGB565. 2592x1944 RGB565 is a ~10 MB frame. Bayer was not tried.
- **HD for the comparison: 1280x720.** This is the PS5520's `csi.HD` and the size closest in pixel count to the PAG7936's
  1280x800. 1280x960 also holds 30 fps (probe).
- **Inference.** `/rom/yolov8n_192.tflite` (YOLOv8n person detector, 192x192 input) on the NPU, with `YoloV8(threshold=0.4)`,
  runs on every frame at 30 fps up to **1920x1080** (29.34/s). At 2592x1944 the loop drops to **20.7/s**, because predict
  (including the downscale of the 5 MP frame to 192x192) takes ~44 ms, against ~28–32 ms at 720p/1080p (probe).
  The probe also showed 2560x1440 at 26.6/s; it was not in the power run.
- **Energy per inference** (mean power ÷ inference rate): ~35 mJ at 720p and 1080p, ~50 mJ at 2592x1944.
- **The sensor's cost.** With the camera shut down, idle reads 524 mW, against 496 mW for the same N6 with the PAG7936. Streaming
  costs ~350–400 mW over idle (PAG7936 at 1280x800: ~168 mW). Resolution barely moves it: 874 → 893 → 923 mW from 720p to 5 MP.

## Files

- `n6_ps5520_power_modes.png`: full time series with each mode shaded, plus a 2 s zoom per mode.
- `stats.json`: per mode n, seconds, mean/std mW and mA, p1/p99 mW, bus V, and the board's frame/inference counts.
- `markers_20261207T000149Z.txt`: N6 serial lines (`#P` marks, `#S` fps every 10 s, `#R` per-mode results), time-stamped on the
  Pi monotonic clock.
- `probe_ps5520.py` + `probe.txt`: the size/format sweep, fps and inference timing. `n6_ps5520_modes.py` (board),
  `run_char.sh` + `log_ch1.py` (Pi), `analyze.py`, `main.py.orig` (the N6's `/flash/main.py`, backed up, never overwritten).
- CSVs are not in git (team data rule). They are in `~/NereusData/nereus_Pi_shield_ADIN2111/n6_ps5520_power_char/`: the raw log, plus
  `power_labeled.csv` with a `mode` column.

The run had no deviations. All modes completed, with no capture errors. The N6 woke from its 300 s deep sleep at +300.2 s and
runs its original `main.py` (the LED blinker). The ~620 mW after the wake in the plot is that blinker at boot defaults. No files were written to the board.

## Caveats

- INA3221: ~0.8 mA / ~4 mW per LSB, uncalibrated, measuring the whole board on 5 V (regulators, sensor, USB PHY with an active
  raw REPL).
- Deep sleep reads ~14.6 mW, the same as the PAG7936 N6 and the AE3, toggling between the same two LSB levels. It is a shared
  floor of the board or the rig, not the MCU (see the AE3 README).
- The PS5520 lens was not refocused. That doesn't matter for power, and there were no people in view (0 detections).
- n = 1 run, one board, no temperature logged.
