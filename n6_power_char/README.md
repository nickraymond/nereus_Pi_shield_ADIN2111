# OpenMV N6 power characterization: deep sleep, idle, video, video + inference (2026-12-06)

Rig: nereus001 (Pi 5), OpenMV N6 (MicroPython 1.28 / OpenMV firmware, PAG7936 sensor, cid 0x7936) on USB `/dev/ttyACM0`.
Power: Adafruit INA3221 on I2C bus 1 @0x40, channel 1 = the N6's 5 V USB supply, read every 5 ms
(246,000 samples over 1,230 s, 0 read errors). Run 11:20–11:40 AM PT.

| Mode | Window | Mean mW | Std mW | Mean mA @ 5 V | Std mA |
|---|---|---:|---:|---:|---:|
| Deep sleep (`machine.deepsleep(300000)`) | 297 s | **14.7** | 2.6 | 2.86 | 0.51 |
| Idle (camera shut down, `time.sleep_ms(100)` loop) | 240 s | **496** | 4.7 | 96.8 | 0.9 |
| Video stream, 1280x800 RGB565 @ 30 fps | 240 s | **664** | 121 | 129.6 | 23.7 |
| Video + YOLOv8n person detection on every frame | 240 s | **807** | 124 | 157.6 | 24.3 |

mA is the INA3221 current; bus voltage was 5.12–5.15 V.

- **Video**: 1280x800 RGB565, the PAG7936's full frame (FHD and SXGA are refused by the sensor). `cam.framerate(30)`, `snapshot()` in a loop, and the driver reuses its frame buffers. Nothing is stored or streamed (per Nick: stream, don't record).
  Achieved **29.41 fps** (7,059 frames in 240 s). Every 10 s report read 29.34–29.41 fps.
- **Inference**: `/rom/yolov8n_192.tflite` (YOLOv8n, 192x192 input, 1 class "person", ships in the N6 ROM) on the NPU,
  with `ml.postprocessing.ultralytics.YoloV8(threshold=0.4)` on every frame. **29.41 inferences/s = every frame**
  (7,059 inferences in 7,059 frames), and the video rate held at 29.41 fps. predict + postprocess took ~29 ms per frame
  (bench probe), so the sensor's 30 fps is the limit, not the NPU. No people were in view (0 detections).
- Increments: the camera at 1280x800 @ 30 fps adds ~168 mW over idle, and inference on every frame adds ~143 mW more.

## Files

- `n6_power_modes.png`: full time series with each mode shaded, plus a 2 s zoom panel per mode.
- `stats.json`: per-mode n, seconds, mean/std mW and mA, p1/p99 mW, bus V, and the N6's own frame/inference counts.
- `markers_20261206T191957Z.txt`: N6 serial lines (`#P` mode marks, `#S` 10 s fps, `#R` mode results), each time-stamped
  on the Pi's monotonic clock, the same clock as the logger's `mono_s`.
- `n6_modes.py` (N6, run with `mpremote run`), `run_char.sh` + `log_ch1.py` (Pi), `analyze.py` (stats + plot),
  `probe_camera_npu.py` (resolution / fps / NPU timing probe).
- CSVs (not in git, per the team data rule): `~/NereusData/nereus_Pi_shield_ADIN2111/n6_power_char/`:
  `power_20261206T191957Z.csv` (raw) and `power_labeled.csv` (adds a `mode` column: pre_run, *_warmup, idle,
  video, video_inference, deep_sleep, transition, after_wake).

## Method

One `mpremote run` script on the N6: LEDs off. Then idle: 20 s warm-up and 240 s measured. Then video: 20 s + 240 s. Then video + inference: 20 s + 240 s.
After that, `cam.shutdown(True)` and a single 300 s deep sleep. The deep-sleep window runs from 2 s after the marker to 0.5 s before the wake
(wake seen at 299.4 s). After the wake, the N6's original `/flash/main.py` (the LED blinker) runs again, and it was left in place.
The run wrote no files on the N6.

## Caveats

- INA3221 resolution is 40 µV shunt LSB, which is ~0.8 mA / ~4 mW at this shunt. It is uncalibrated, so read the
  deep-sleep figure as roughly 15 mW (it toggles between two LSB levels, 2.4 and 3.2 mA). It matches the earlier 5 s-cycle
  test (`../n6_sleep_test`, 14.7 mW in its 200 ms-guarded windows).
- These are whole-board figures on the 5 V USB input (regulators, sensor, USB PHY), not the STM32N6 alone. USB was
  enumerated and a raw REPL was active in every awake mode.
- Idle is high (~500 mW, close to the 513 mW awake average in the earlier test). A `time.sleep_ms` loop evidently saves
  little in this firmware. `machine.lightsleep` or clock scaling may idle lower, but this run did not test them.
- The video modes swing at the frame rate (600 ↔ 900 mW in video, peaks to ~1.2 W with inference: see the zooms). With 5 ms
  sampling, the std mostly shows this ripple, not run-to-run drift.
- No temperature was logged: the rig has no sensor on the N6, and I did not look for a die-temperature reading in the firmware.
- n = 1 run, one board, indoor scene with no people in view (detections = 0, so postprocessing cost is the minimum).
