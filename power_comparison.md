# OpenMV N6 vs AE3 power (2026-12-06)

Measured on the same rig: nereus001, INA3221 CH1 on the board's 5 V USB supply, 5 ms samples, 240 s per mode after a 20 s warm-up.
Both boards use the same PAG7936 sensor and the same YOLOv8n-192 person detector (`/rom/yolov8n_192.tflite`) on their NPUs.
Frames are overwritten in RAM; nothing is recorded or streamed. Details, plots and caveats are in
[n6_power_char/README.md](n6_power_char/README.md) and [ae3_power_char/README.md](ae3_power_char/README.md).

| Board | Mode | Video | Achieved fps | Inferences/s | mW (mean ± std) | mA @ 5 V (mean ± std) |
|---|---|---|---:|---:|---:|---:|
| N6 | Deep sleep | – | – | – | 14.7 ± 2.6 | 2.86 ± 0.51 |
| N6 | Idle | – | – | – | 496 ± 5 | 96.8 ± 0.9 |
| N6 | Video 30 fps | 1280x800 | 29.41 | – | 664 ± 121 | 129.6 ± 23.7 |
| N6 | Video 30 fps + inference | 1280x800 | 29.41 | 29.41 (every frame) | 807 ± 124 | 157.6 ± 24.3 |
| AE3 | Deep sleep | – | – | – | 14.6 ± 2.1 | 2.82 ± 0.40 |
| AE3 | Idle | – | – | – | 180 ± 2 | 35.0 ± 0.3 |
| AE3 | Video 15 fps | 1280x800 | 14.95 | – | 214 ± 61 | 41.6 ± 11.9 |
| AE3 | Video 15 fps + inference | 1280x800 | 7.50 | 7.50 (every other frame) | 234 ± 94 | 45.6 ± 18.4 |
| AE3 | Video 30 fps | 640x400 | 30.00 | – | 201 ± 42 | 39.1 ± 8.1 |
| AE3 | Video 30 fps + inference | 640x400 | 18.78 | 18.78 (~5 of 8 frames) | 257 ± 82 | 50.1 ± 16.0 |

Takeaways:
- Awake, the AE3 draws about a third of the N6's power: idle 180 vs 496 mW. With video + inference it draws 234–257 vs 807 mW.
- Only the N6 does HD at 30 fps with inference on every frame. On the AE3, 1280x800 tops out at 15 fps, and the largest 30 fps size
  is 640x400. Its NPU takes ~42 ms per YOLOv8n-192 inference (N6 ~29 ms), so it can't keep up with every frame.
- Energy per inference, roughly mean power ÷ inference rate: N6 ~27 mJ, AE3 ~31 mJ at 1280x800 and ~14 mJ at 640x400.
- Deep sleep reads the same ~15 mW on both boards. That is most likely a floor of the board's power parts or of the rig
  (INA3221 resolution ~4 mW), so it doesn't separate the two MCUs.
