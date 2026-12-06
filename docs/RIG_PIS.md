# Rig Pis: who is who

Checked 2026-12-06 (Sun, ~10:50 AM Pacific) from Nick's MacBook over Tailscale. Only read-only
identification was run (`hostname`, `/proc/device-tree/model`, `lsusb`, `/dev/serial/by-id`, an
INA3221 ID read). "Unknown" means it was not checked live today.

| Tailscale name | Tailscale IP | Pi model / OS | Attached (live check) | Role | Tailscale status | Source |
|---|---|---|---|---|---|---|
| `nereus001` | 100.95.205.55 | Raspberry Pi 5 Model B Rev 1.1; Debian 13 (trixie), kernel 6.18.39+rpt-rpi-2712 | **OpenMV N6** (USB 37c5:1206, serial 020023000450433547373200, `/dev/ttyACM0`, OpenMV v5.0.0, MicroPython 1.28.0); a second OpenMV board (USB 37c5:16e3 "OpenMV Camera", serial 08602ac000000000, `/dev/ttyACM1`); **INA3221 power monitor** on I2C bus 1 at 0x40 (manuf 0x5449, config 0x7127), CH1 = the N6's 5 V, CH2/CH3 read 0 | **N6 power rig** (N6 eval, deep-sleep tests); also runs `t1l-stream-server.service` (ADIN_SPI_OpenMV) | online | live check |
| `nereus000` | 100.82.38.22 | unknown (offline) | unknown (offline) | Earlier bench power rig: INA3221 and both camera boards on its USB, per ADIN_SPI_OpenMV `pi/workbench/POWER_RIG.md` (Aug–Sep 2026) | **offline**, last seen ~2026-12-01 (5 d before the check); SSH and `tailscale ping` time out | docs only |
| `nereus002` | 100.93.55.68 | unknown (Tailscale SSH asks for a browser re-auth; not done) | unknown | Pool/dive camera rig (IMX708 + N6 / AE3, dive autostart, open Wi-Fi `nereus002`), per nereus-camera-test-rig docs. Its test cards say not to touch it from the N6 bench | online | docs only |

## Notes

- The N6 rig's power numbers are raw INA3221 readings: 0.05 Ω shunt, 40 µV/LSB = 0.8 mA per count
  (~4 mW at 5 V). The rig's known-load check (SPEC_n6_eval must do 3) is still open, so mW is
  "not validated".
- CH1 measures the 5 V USB rail into the N6, so it includes the board's own regulators and USB
  circuitry, not the STM32N6 core alone.
- To refresh this table: `ssh pi@<host> "hostname; tr -d '\0' </proc/device-tree/model; lsusb; ls -l /dev/serial/by-id"`.
