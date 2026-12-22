# Unattended bench: Spotter bus power

`spotter_bus.py` lets an agent power a shield from a Spotter's Bristlemouth bus over SSH, and cuts the bus if a test
runs long. It runs on the Pi that holds that Spotter's USB console, beside `spotter_serial_monitor.py`
(bm_cam_legacy `tools/`), and only uses the monitor's `cmd.txt` and console log. How it works, and what "off" means,
is in the script's header.

**Not run against a real Spotter yet.** The commands and console lines come from bm_cam_legacy (Sprint23 RESULTS,
`spotter-usb-power-cycle`, `hil_bus_always_on.sh`); the tests use a simulated Spotter.

## Rules

- `allow_send` stays `false` until Nick has said this Spotter may be switched and the shield is alone on its bus.
- A new board's first power (stage 0) stays on the bench supply at 100 mA. No current limit was found for the Spotter.
- `on` refuses if the guard is not running, or if the shield's Pi is up (a commit cuts its power).
- Restart the shield's Pi with `reboot`, not the bus: a hard cut corrupted an SD card before, and every commit also
  causes a cellular sync.

## Setup, on the Pi with the Spotter

```bash
cd ~/nereus_Pi_shield_ADIN2111/bringup/bench
cp spotter_bus.example.json spotter_bus.json      # fill in; git-ignored
ssh -o BatchMode=yes pi@shieldhost.local 'sudo -n true' && echo OK    # this Pi must reach the shield's Pi by key
sudo cp shield-bus-guard.service /etc/systemd/system/ && sudo systemctl enable --now shield-bus-guard
python3 spotter_bus.py status
```

## A run

```bash
python3 spotter_bus.py on --minutes 30
python3 spotter_bus.py extend --minutes 15     # 15 min from now; 120 min in total at most
python3 spotter_bus.py off
journalctl -u shield-bus-guard -n 50           # what the guard did
```

## To prove on the bench before the first unattended run

- [ ] `on --minutes 5`, then leave it: the guard halts the Pi and the bus reads 0 V at the shield
- [ ] The same with the SSH session killed, and with the shield's Pi hung
- [ ] Reboot this Pi during a run: the bus is cut when it is back
- [ ] The bridge accepts and holds `sampleIntervalMs 5400000`, and a scheduled wake ends with the Pi halted
- [ ] How long the cut takes (expected about 2 min after the commit)

Not covered: if this Pi or the monitor stays down during a run, the bus stays on until they are back.

Tests: `python3 -m unittest discover bringup/bench/tests`
