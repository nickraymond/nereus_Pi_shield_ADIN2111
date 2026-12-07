# N6 + PS5520: urchin detector (m2) and segmenter (m3) on full frames: power at 720p, 1080p and 5 MP (2026-12-06)

Same rig and method as [../n6_ps5520_power_char](../n6_ps5520_power_char/README.md): the same N6, PS5520 5 MP sensor
(cid 0x5520), INA3221 CH1 on the N6's 5 V, 5 ms samples, 0 read errors. The run went from 5:47 to 6:17 PM PT.
All configurations side by side: [../power_comparison.md](../power_comparison.md).

## The models (urchin_detector_pipeline, docs/MILESTONE_1.md @ cad4d76c, 2026-12-03)

| Name | Task | Architecture | Input | Score on Nick's 13 test frames (int8, N6) | N6 file |
|---|---|---|---|---|---|
| m2 `rc1-yolox-nano-relu6-conv-256-c1` | urchin detector | YOLOX-Nano, ReLU6 | 256x256 int8 | box AP50 0.800 | 1,138,232 B, sha256 0774dc02… |
| m3 `rc1m3-yoloxproto-nano-conv-256-c1` | urchin instance segmenter | yoloxproto-nano | 256x256 int8 | box AP50 0.838, mask AP50 0.827 | 1,321,792 B, sha256 ce7d5a4f… |

The N6 files are `targets/n6/model_int8.tflite` from `~/NereusData/urchin_detector_pipeline/bench_app_3/fit/<name>/`.
They were compiled with ST Edge AI Core v4.0.0, `--target stm32n6 --relocatable`, the OpenMV default profile. m3 is byte-identical to the
copy in the bench's Dec 1 N6 image.

## Results

Camera RGB565 at 30 fps. Every frame is cut into 256-px tiles at native resolution, covering the whole frame (`ceil(W/256) x ceil(H/256)`,
the last row and column flush with the edge). Every tile goes through the model: a raw `predict`, no box or mask decode.
Each window is 240 s after a 20 s warm-up.

| Frame | Tiles / frame | Model | Frames/s | Tiles (inferences)/s | ms / tile | Mean mW ± std | Mean mA @ 5 V ± std | mJ / tile | mJ / frame |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 1280x720 | 15 | m2 detector | 5.77 | 86.5 | 11.4 | **997** ± 89 | 195.3 ± 17.6 | 11.5 | 173 |
| 1280x720 | 15 | m3 segmenter | 2.93 | 44.0 | 22.5 | **1028** ± 187 | 201.4 ± 36.8 | 23.3 | 350 |
| 1920x1080 | 40 | m2 detector | 2.00 | 79.8 | 12.4 | **1001** ± 95 | 196.2 ± 18.8 | 12.5 | 502 |
| 1920x1080 | 40 | m3 segmenter | 1.02 | 40.7 | 24.5 | **1025** ± 185 | 200.8 ± 36.5 | 25.2 | 1,008 |
| 2592x1944 | 88 | m2 detector | 0.75 | 65.6 | 15.2 | **991** ± 101 | 194.1 ± 19.9 | 15.1 | 1,328 |
| 2592x1944 | 88 | m3 segmenter | 0.40 | 35.1 | 28.5 | **1014** ± 180 | 198.7 ± 35.5 | 28.9 | 2,548 |
| idle (camera off, 60 s check) | – | – | – | – | – | 528 ± 5 | 103.0 ± 1.0 | – | – |

- "ms / tile" is the N6's own timing of the tile loop (crop, scale, predict). It matches the bench's 10.67 ms (m2) and
  25.39 ms (m3) per tile.
- At 1080p and 5 MP the per-tile time rises, because the board crops each tile out of a bigger frame.
- Power hardly depends on model or resolution: ~1.0 W in every mode. The NPU is busy all the time, so the power is
  ~1 W and the frame rate is what changes.
- Against the PS5520 video-only baselines (874 / 893 / 923 mW, `../n6_ps5520_power_char`), the models add only ~70–150 mW.
  YOLOv8n-192 on one whole frame added ~100–140 mW.
- **Pipeline-style frame** (the milestone's 24 tiles of a frame resized to 772x579): from the ms/tile above, ~3.7 frames/s
  for m2 and ~1.8 for m3, at the same ~1.0 W.

## How the models were put on the N6 (Nick's go, 2026-12-07 01:39 UTC; kept on the board as he asked)

1. **Image.** `build_romfs.py` (the pipeline's own `romfs.with_ours`, the D82 route) builds OpenMV v5.0.1's stock
   romfs0.img entries (17, sha256 16a4e3bc…) followed by m2 and m3. The result is 15,037,248 B, sha256 `490160d2…ecad92`.
2. **Backup.** The N6 went into its bootloader (`machine.bootloader()`), and `dfu-util -a 3 -U` read back the whole ROMFS0 partition:
   25,165,828 B, sha256 `76f32733…68d3d7`. Its first 12,577,076 B equal the stock v5.0.1 image (sha256 16a4e3bc…), so the board
   was on stock.
3. **Write.** `dfu-util -a 3 -D` (alt 3 = ROMFS0 only; alt 0, the bootloader, never written). The read-back's first
   15,037,248 B have sha256 `490160d2…`, which matches. The board was booted with `dfu-util -a 2 -U … -R`, a read of the filesystem
   partition (saved).
4. `/rom` lists the 17 stock entries plus `rc1-yolox-nano-relu6-conv-256-c1.tflite` and `rc1m3-yoloxproto-nano-conv-256-c1.tflite`.

**The models stay on the N6** (Nick: "keep them on there after the test"). **The way back to stock**: write the backup with
`dfu-util -a 3 -D n6_romfs0_before_urchin_20261207.bin` (its first 25,165,824 B; the last 4 are dfu-util read padding), then
verify by read-back. The backup, the filesystem read and the image are on nereus001 in `~/n6_urchin_power_char/romfs/` and on the laptop in
`~/NereusData/nereus_Pi_shield_ADIN2111/n6_urchin_power_char/`. The N6's `/flash/main.py` (the blinker) was not changed.

## Files

`n6_urchin_power_modes.png` (time series + 2 s zooms), `stats.json`, `markers_20261207T014706Z.txt`, `n6_urchin_modes.py`
(board), `run_char.sh` + `log_ch1.py` (Pi), `analyze.py`, `probe_urchin.py` (load + per-tile timing), `build_romfs.py`,
`dfu_*.log`. Raw power CSV + labeled CSV: `~/NereusData/nereus_Pi_shield_ADIN2111/n6_urchin_power_char/` (not in git).

## Caveats

- Raw predict only. No box decode, NMS or mask assembly on the board, so a real pipeline adds some CPU time per frame. No
  urchins were in view, and the tile input is a crop of the live frame at native scale. The milestone's accuracy numbers were measured on frames
  resized by 0.603, so detection quality at native 5 MP tiles is untested.
- Input scaling follows the model's quantization (scale 1, zero point -128: raw 0..255 pixels, as the bench's `tile_input`).
- INA3221 ~4 mW LSB, uncalibrated, whole board on 5 V. n = 1 run, no temperature.
