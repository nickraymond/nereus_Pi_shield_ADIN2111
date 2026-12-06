# OpenMV AE3 power characterization: deep sleep, idle, video at 15 and 30 fps, with and without inference (2026-12-06)

Same rig and method as [../n6_power_char](../n6_power_char/README.md). nereus001 (Pi 5) with the OpenMV AE3
(Alif AE302F80F55D5AE, MicroPython 1.28, firmware v1.28.0-64 2026-09-05, PAG7936 sensor, cid 0x7936) on USB `/dev/ttyACM0`
in place of the N6. INA3221 on I2C bus 1 @0x40, channel 1 = the board's 5 V USB supply, read every 5 ms
(572,000 samples over two runs, 0 read errors). The runs went from 12:43 to 1:32 PM PT. N6 vs AE3 side by side: [../power_comparison.md](../power_comparison.md).

| Mode | Video | Achieved fps | Inferences/s | Mean mW | Std mW | Mean mA @ 5 V | Std mA |
|---|---|---:|---:|---:|---:|---:|---:|
| Deep sleep (`machine.deepsleep(300000)`) | – | – | – | **14.6** | 2.1 | 2.82 | 0.40 |
| Idle (camera shut down, `time.sleep_ms(100)` loop) | – | – | – | **180** | 1.8 | 35.0 | 0.35 |
| Video 15 fps | 1280x800 RGB565 | 14.95 | – | **214** | 61 | 41.6 | 11.9 |
| Video 15 fps + YOLOv8n | 1280x800 RGB565 | 7.50 | 7.50 | **234** | 94 | 45.6 | 18.4 |
| Video 30 fps | 640x400 RGB565 | 30.00 | – | **201** | 42 | 39.1 | 8.1 |
| Video 30 fps + YOLOv8n | 640x400 RGB565 | 18.78 | 18.78 | **257** | 82 | 50.1 | 16.0 |

Each window is 240 s after a 20 s warm-up (deep sleep: 297 s). Bus voltage was 5.14–5.15 V.

## What the AE3 can do

- **HD**: the PAG7936's 1280x800 full frame runs at **15 fps** on the AE3, even with `framerate(30)` set (the probe read
  15.0 fps with no limit set, at 30 and at 15). The N6 reads the same sensor at 30 fps.
- **30 fps**: the largest size that holds 30 fps is **640x400** (`csi.VGA` on this sensor). The sizes in between that I tried
  (`WVGA2` 752x480, `WVGA`, `SVGA` 800x600, `WXGA`) are refused by the sensor driver ("Sensor control failed").
- **Inference**: `/rom/yolov8n_192.tflite` (the same YOLOv8n person detector as on the N6, in the AE3's ROM) on the Ethos-U
  NPU, with `YoloV8(threshold=0.4)` postprocessing. That takes ~42–43 ms a frame (on the N6, ~29 ms). Each loop does
  snapshot + predict, so the processed rate drops:
  - 1280x800: **7.5 inferences/s** = every other frame of the 15 fps stream.
  - 640x400: **18.8 inferences/s** = ~5 of every 8 frames of the 30 fps stream.
  - In both cases every frame the loop takes gets an inference; "Achieved fps" above is the loop's rate. The sensor keeps
    running at its set rate.

## Files

- `ae3_power_modes.png`: full time series with each mode shaded, plus a 2 s zoom per mode.
- `stats.json`: per mode n, seconds, mean/std mW and mA, p1/p99 mW, bus V, and the board's own frame/inference counts.
- `markers_20261206T204336Z.txt` (part 1) and `markers_20261206T211657Z.txt` (part 2): AE3 serial lines (`#P` mode marks,
  `#S` fps every 10 s, `#R` per-mode results), each time-stamped on the Pi monotonic clock (the logger's `mono_s`).
- `ae3_modes.py` and `ae3_modes_part2.py` (board), `run_char.sh` / `run_char_part2.sh` + `log_ch1.py` (Pi), `analyze.py`,
  `probe_ae3.py` / `probe_ae3_infer.py` (resolution/fps and inference timing probes), `main.py.orig` (the board's
  `/flash/main.py`, backed up; never overwritten).
- CSVs are not in git (team data rule). They are in `~/NereusData/nereus_Pi_shield_ADIN2111/ae3_power_char/`: the two raw logs, plus
  `power_labeled.csv` with a `mode` column.

## How the run went (deviations)

1. **AE3 wedge during probing.** A resolution probe that asked for `csi.BAYER` at 1280x800 hung the AE3. After that it
   stopped enumerating on USB (error -71) and drew a steady ~320 mW. The rig's recovery ladder and port power switching
   could not reset it, and nereus001 has no UPS. Nick power-cycled it by hand. Bayer was not tried again.
2. **Part 1 / part 2.** Part 1 ran idle and both 1280x800 modes. Then the switch to 640x400 in the same script timed out
   ("Frame capture has timed out") 13 s into its warm-up. I reset the AE3 and ran part 2 from a fresh boot:
   640x400 video, video + inference, then deep sleep. Both logs share the Pi monotonic clock. In the plot,
   1,000–1,900 s is part 1's logger still running after the timeout (camera left streaming), and 1,900–2,030 s is the gap
   before part 2. No window was taken from those stretches.
3. The AE3 woke from its 300 s deep sleep (back on USB at +300.0 s) and runs its original `main.py` (the LED blinker). No
   files were written to its flash.

## Caveats

- INA3221: ~0.8 mA / ~4 mW per LSB, uncalibrated. The whole board on 5 V (regulators, sensor, USB PHY with
  an active raw REPL), not the Alif SoC alone.
- **Deep sleep is identical to the N6 (14.6 vs 14.7 mW): both toggle between the same two LSB levels (2.4 and 3.2 mA).** That
  points to a floor shared by the boards or the rig (common power parts, or the INA3221 offset), not the MCUs. Read it as
  "~15 mW or less, at the edge of what this setup can resolve". A finer meter (µA range) is needed to tell the two apart.
- The video modes swing at the frame rate (zooms). The std mostly shows that ripple.
- n = 1 run, one board, indoor scene with no people (0 detections, so postprocessing cost is at its minimum), no temperature
  logged.
