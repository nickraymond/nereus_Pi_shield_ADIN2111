# OpenMV N6 (PAG7936 and PS5520) vs AE3 power, plus the urchin models (2026-12-06)

The N6 was measured twice, with its 1 MP PAG7936 module and with the 5 MP PS5520 module (same board, module swapped by Nick).

Measured on the same rig: nereus001, INA3221 CH1 on the board's 5 V USB supply, 5 ms samples, 240 s per mode after a 20 s warm-up.
All runs use the same YOLOv8n-192 person detector (`/rom/yolov8n_192.tflite`) on the board's NPU, in RGB565.
Frames are overwritten in RAM; nothing is recorded or streamed. Details, plots and caveats are in
[n6_power_char/README.md](n6_power_char/README.md) (N6 + PAG7936), [n6_ps5520_power_char/README.md](n6_ps5520_power_char/README.md)
(N6 + PS5520), [ae3_power_char/README.md](ae3_power_char/README.md) and
[n6_urchin_power_char/README.md](n6_urchin_power_char/README.md) (urchin models).

| Board + sensor | Mode | Video | Achieved fps | Inferences/s | mW (mean ± std) | mA @ 5 V (mean ± std) |
|---|---|---|---:|---:|---:|---:|
| N6 + PAG7936 (1 MP) | Deep sleep | – | – | – | 14.7 ± 2.6 | 2.86 ± 0.51 |
| N6 + PAG7936 (1 MP) | Idle | – | – | – | 496 ± 5 | 96.8 ± 0.9 |
| N6 + PAG7936 (1 MP) | Video 30 fps | 1280x800 | 29.41 | – | 664 ± 121 | 129.6 ± 23.7 |
| N6 + PAG7936 (1 MP) | Video 30 fps + inference | 1280x800 | 29.41 | 29.41 (every frame) | 807 ± 124 | 157.6 ± 24.3 |
| N6 + PS5520 (5 MP) | Deep sleep | – | – | – | 14.6 ± 2.7 | 2.83 ± 0.52 |
| N6 + PS5520 (5 MP) | Idle | – | – | – | 524 ± 5 | 102.2 ± 1.0 |
| N6 + PS5520 (5 MP) | Video 30 fps | 1280x720 | 29.34 | – | 874 ± 15 | 171.1 ± 2.9 |
| N6 + PS5520 (5 MP) | Video 30 fps + inference | 1280x720 | 29.34 | 29.34 (every frame) | 1018 ± 146 | 199.5 ± 28.9 |
| N6 + PS5520 (5 MP) | Video 30 fps | 1920x1080 | 29.34 | – | 893 ± 24 | 174.9 ± 4.8 |
| N6 + PS5520 (5 MP) | Video 30 fps + inference | 1920x1080 | 29.34 | 29.34 (every frame) | 1035 ± 136 | 202.9 ± 26.9 |
| N6 + PS5520 (5 MP) | Video 30 fps | 2592x1944 | 29.34 | – | 923 ± 16 | 180.7 ± 3.1 |
| N6 + PS5520 (5 MP) | Video 30 fps + inference | 2592x1944 | 20.72 | 20.72 (~7 of 10 frames) | 1027 ± 129 | 201.4 ± 25.6 |
| AE3 + PAG7936 (1 MP) | Deep sleep | – | – | – | 14.6 ± 2.1 | 2.82 ± 0.40 |
| AE3 + PAG7936 (1 MP) | Idle | – | – | – | 180 ± 2 | 35.0 ± 0.3 |
| AE3 + PAG7936 (1 MP) | Video 15 fps | 1280x800 | 14.95 | – | 214 ± 61 | 41.6 ± 11.9 |
| AE3 + PAG7936 (1 MP) | Video 15 fps + inference | 1280x800 | 7.50 | 7.50 (every other frame) | 234 ± 94 | 45.6 ± 18.4 |
| AE3 + PAG7936 (1 MP) | Video 30 fps | 640x400 | 30.00 | – | 201 ± 42 | 39.1 ± 8.1 |
| AE3 + PAG7936 (1 MP) | Video 30 fps + inference | 640x400 | 18.78 | 18.78 (~5 of 8 frames) | 257 ± 82 | 50.1 ± 16.0 |

## Urchin models on the N6 + PS5520 (m2 detector, m3 segmenter; every 256-px tile of each frame, raw predict)

| Frame | Tiles / frame | Model | Frames/s | Tiles/s | ms / tile | mW (mean ± std) | mA @ 5 V (mean ± std) | mJ / frame |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| 1280x720 | 15 | m2 detector (box AP50 0.80) | 5.77 | 86.5 | 11.4 | 997 ± 89 | 195.3 ± 17.6 | 173 |
| 1280x720 | 15 | m3 segmenter (mask AP50 0.83) | 2.93 | 44.0 | 22.5 | 1028 ± 187 | 201.4 ± 36.8 | 350 |
| 1920x1080 | 40 | m2 detector | 2.00 | 79.8 | 12.4 | 1001 ± 95 | 196.2 ± 18.8 | 502 |
| 1920x1080 | 40 | m3 segmenter | 1.02 | 40.7 | 24.5 | 1025 ± 185 | 200.8 ± 36.5 | 1,008 |
| 2592x1944 | 88 | m2 detector | 0.75 | 65.6 | 15.2 | 991 ± 101 | 194.1 ± 19.9 | 1,328 |
| 2592x1944 | 88 | m3 segmenter | 0.40 | 35.1 | 28.5 | 1014 ± 180 | 198.7 ± 35.5 | 2,548 |

Takeaways:
- Urchin models on the N6 + PS5520 hold ~1.0 W whatever the model or resolution: the NPU stays busy, so frame rate is what
  changes. Covering the whole frame in 256-px tiles: m2 5.8 / 2.0 / 0.75 frames/s and m3 2.9 / 1.0 / 0.40 frames/s at 720p /
  1080p / 5 MP, or ~3.7 (m2) and ~1.8 (m3) frames/s on the pipeline's 24-tile frame.
- The N6 + PS5520 streams up to the full 2592x1944 at 30 fps, at 874–923 mW. Resolution barely changes power; the sensor itself costs
  the most. It runs YOLOv8n on every frame at 30 fps up to 1920x1080 (~1.03 W), and ~21/s at 2592x1944 (~1.03 W).
- Against the 1 MP PAG7936 on the same N6, the PS5520 adds ~200–230 mW (video + inference 807 → 1018–1035 mW). Energy per
  inference: ~35 mJ at 720p/1080p, ~50 mJ at 5 MP.
- Awake, the AE3 draws about a third of the N6's power: idle 180 vs 496 mW (N6 + PAG7936). With video + inference it draws 234–257 vs 807 mW (N6 + PAG7936) or ~1,030 mW (N6 + PS5520).
- Only the N6 does HD at 30 fps with inference on every frame. On the AE3, 1280x800 tops out at 15 fps, and the largest 30 fps size
  is 640x400. Its NPU takes ~42 ms per YOLOv8n-192 inference (N6 ~29 ms), so it can't keep up with every frame.
- Energy per inference, roughly mean power ÷ inference rate: N6 + PAG7936 ~27 mJ, AE3 ~31 mJ at 1280x800 and ~14 mJ at 640x400.
- Deep sleep reads the same ~15 mW on every configuration. That is most likely a floor of the board's power parts or of the rig
  (INA3221 resolution ~4 mW), so it doesn't separate the two MCUs.
