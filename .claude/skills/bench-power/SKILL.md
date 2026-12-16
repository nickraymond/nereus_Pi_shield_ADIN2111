---
name: bench-power
description: Measure the OpenMV N6's (or AE3's) power on the nereus001 bench Pi with its INA3221 meter while a board script runs, such as video capture, H.264 encode, inference or transfer, and report mW, mA and mJ per frame or inference. Use when Nick asks for power draw, current, energy, a power bench or battery cost of anything on the bench camera.
---

# Bench power: INA3221 on nereus001

Sources: `ADIN_SPI_OpenMV` `pi/workbench/POWER_RIG.md` and `power_log.py`, `nereus-camera-test-rig`
`scripts/ina3221_log.py`, and this repo's `n6_*_power_char/` runs (method and baselines).
`nereus_hil_testing` has no power instructions (checked 2026-12-16).

## The rig

| | nereus001 (this skill) | nereus000 (`POWER_RIG.md`) |
|---|---|---|
| Chip | INA3221, I2C bus 1, 0x40, 0.05 ohm shunts | same |
| N6 5 V | **CH1** | CH2 (AE3 is CH1) |
| Config | 0x7127, no averaging, left as found | 0x7527, written by `power_log.py` |

- **Read-only on nereus001.** Don't run `power_log.py` without `--probe` there: it rewrites the config, and the baselines
  below were taken at 0x7127.
- The meter sees only the board's 5 V USB supply: the whole board, not the chip alone. If the board also gets power another
  way (such as from a mote), the reading is too low. Check the wiring first.
- Resolution is about 0.8 mA / 4 mW, uncalibrated. Nick swaps modules and boards, so confirm what is on CH1.

## Before a run

1. **The board's owner agrees.** `mpremote run` stops whatever the N6 is running (its `main.py` may be the BM node).
   Don't kill another process that holds the port.
2. Find the board in `ls -l /dev/serial/by-id/`. Use that path, never `ttyACM0`: the Spotter is a ttyACM too, and a firmware
   flash can change the camera's by-id name.
3. Record the firmware (`os.uname()`, `omv.version_string()`), `/rom` listing, sensor and SD card with the result. Don't
   assume a model or the H.264 build is still on the board.
4. Check the meter. This writes no file on the Pi:

   ```bash
   ssh pi@nereus001 '~/nereus-camera-test-rig/.venv/bin/python -' < .claude/skills/bench-power/scripts/log_power.py
   ```

   Expect about 5.1 V and 0 errors. 0 mA with the board on means its 5 V is not going through the shunt: stop.

## The board script

Print one line per event; the runner adds the Pi's clock.

```python
print("#P", time.ticks_ms(), "fhd_h264_warm")   # 20 s warm-up; *_warm windows are not reported
print("#P", time.ticks_ms(), "fhd_h264")        # measured window starts
print("#R", time.ticks_ms(), "fhd_h264", "frames", frames, "infs", infs)   # window ends
print("#E", time.ticks_ms(), "fhd_h264", repr(e))   # any error
print("#P", time.ticks_ms(), "end")
```

- Use 240 s windows after a 20 s warm-up, as in the baselines. Always include an idle window (camera off).
- Change one thing per window. For video plus a model: idle, capture, capture + encode, capture + encode + SD write, then each
  with the detector and with the segmenter.
- Count frames that were really captured, encoded or written, not the frame rate you asked for.
- Start from `n6_urchin_power_char/n6_urchin_modes.py` (tiled inference at 720p, 1080p and 5 MP).

## Run and analyze

```bash
ssh pi@nereus001 mkdir -p bench_power/tools
scp .claude/skills/bench-power/scripts/{log_power.py,run_power.sh} my_modes.py pi@nereus001:bench_power/tools/
ssh pi@nereus001 'cd bench_power/tools && nohup ./run_power.sh my_modes.py fhd_h264 > last_run.log 2>&1 &'
```

Files land in `~/bench_power/<UTC>_<label>/` on the Pi: `power.csv`, `markers.txt`, `logger.log` and the script. `MAX_S` is the
time limit (3600 s), `PORT` picks the board when there are two, `CH` picks the channel. Copy the folder to
`~/NereusData/nereus_Pi_shield_ADIN2111/<run>/` (raw data never goes in git), then:

```bash
python3 .claude/skills/bench-power/scripts/power_windows.py power.csv markers.txt --json stats.json
```

Afterwards the board sits at its prompt. Restart its own app with `mpremote connect <by-id> reset`, and check that it came back.

## Trust the numbers only if

- Read errors are 0, there are no `CHECK:` lines, and every planned window is in the table.
- Idle and load differ. A flat trace means the shunt is not in the path.
- Idle is near the baseline for the same sensor. If not, find out why first.

| N6, stock v5.0.1, 2026-12-06 | mW |
|---|---:|
| Deep sleep | ~15 |
| Idle, camera off: PAG7936 / PS5520 | 496 / 524 |
| PS5520 video at 30 fps: 720p / 1080p / 2592x1944 | 874 / 893 / 923 |
| PS5520 + urchin detector (m2) or segmenter (m3), tiled, any size | ~1,000 |

No H.264 encode or SD write power has been measured yet. mJ per frame or inference is gross (whole board); for the added
cost, subtract the idle or video-only mean. Report mean ± std, window length, n, firmware, sensor and scene, and say so when n = 1.

## Traps

- `mpremote` can stall on every other attach on this Pi (seen 2026-12-07 on both boards; a USB reset of that one device
  cleared it). Retry once, then tell Nick.
- Run markers and logger on the same Pi: both use its monotonic clock, which restarts at a reboot.
