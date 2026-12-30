# Unattended bench: Spotter bus power

`spotter_bus.py` lets an agent power a shield from a Spotter's Bristlemouth bus over SSH, and cuts the bus if a test
runs long. It runs on the Pi that holds that Spotter's USB console, beside `spotter_serial_monitor.py`
(bm_cam_legacy `tools/`), and only uses the monitor's `cmd.txt` and console log. How it works, and what "off" means,
is in the script's header.

**Run on SPOT-33507C on 2026-12-22 with an empty bus**, on v2.16.8 and again after its update to v2.16.11-3 (bridge
v0.13.11), and on 2026-12-29 with shield 0037 and its Pi (nereus004) on the bus.
Commands and console lines come from bm_cam_legacy (Sprint23 RESULTS, `spotter-usb-power-cycle`,
`hil_bus_always_on.sh`); the unit tests use a simulated Spotter.

## Rules

- Only Spotters in `ALLOWED` in `spotter_bus.py` can be switched: SPOT-33507C (Nick, 2026-12-22). `allow_send` stays
  `false` until the shield is known to be alone on its bus. In October that bus carried the camera bmcam004
  (bm_cam_legacy `hil/hil.env.example`), so check first.
- A new board's first power (stage 0) stays on the bench supply at 100 mA. No current limit was found for the Spotter.
  Run `release` before working on a bench supply, so the guard leaves the shield's Pi alone.
- Unplug the shield's Pi from the bus before `release`, and after `restore`: nobody halts it any more, so every later
  scheduled window ends in a hard cut. `restore` goes back to an always-on bus only with `--always-on`.
- `on` refuses if the guard is not running, the disk is nearly full, or anything answers at the shield's Pi's address (a
  commit cuts its power). `dut` must be an IPv4 address reserved for that Pi on the router.
- Run every command as `pi`, never with sudo.
- Lowering `max_total_min` during a run can cut that run at once.
- Restart the shield's Pi with `reboot`, not the bus: a hard cut corrupted an SD card before, and every commit also
  causes a cellular sync.

## Setup, on the Pi with the Spotter

```bash
cd ~/nereus_Pi_shield_ADIN2111/bringup/bench
cp spotter_bus.example.json spotter_bus.json      # fill in dut; git-ignored
ssh -o BatchMode=yes pi@<shield Pi IP> 'sudo -n true' && echo OK    # this Pi must reach the shield's Pi by key
sudo cp shield-bus-guard.service /etc/systemd/system/ && sudo systemctl enable --now shield-bus-guard
python3 spotter_bus.py status
```

## A whole board, unattended

`run_board.py` does one run from start to end: bus on, wait for the shield's Pi, supply current with the Pi idle from the
Spotter's readings (Q12), shieldtest stages 1-5 with `--fitted`, results copied to this Pi, bus off.

```bash
python3 run_board.py --board 0037 --bare --power-bm1    # nothing fitted, Spotter on BM1; passed on 0037 2026-12-29
python3 run_board.py --board 0037 --soak --minutes 120  # no stages: full-speed Bristlemouth traffic, ends on a low battery
python3 run_board.py --board NS-01 --sim       # dry run on the shield's Pi: simulated board, own supply, bus not used
nohup python3 run_board.py --board NS-01 --minutes 30 > run.out 2>&1 &
```

- A board runs only if its id is in `boards_ok` in `spotter_bus.json`. Add it once its first power (stage 0) has passed on
  the bench supply, and its readings are imported on the shield's Pi. The script can't see which board is plugged in: check
  the label when swapping boards.
- With power at BM1 (`--power-bm1`) the shield's own power monitor sees no current, so the next point is the only over-current stop.
- It watches the Spotter's current reading (every 10 s) and cuts the bus above `max_bus_ma` (400, the supply limit from
  stage 0c on). That is slow, and the bridge holds the bus on for about 2 min after a cut starts: it does not replace a
  current limit.
- It also stops when the Spotter prints no reading for 60 s: the cut is then sent without a read-back and stays
  with the guard until the console confirms it.
- Results go to `~/NereusData/nereus_Pi_shield_ADIN2111/bringup/<board>/` on this Pi, with the Spotter's readings of the run
  as `bus_<time>.log`. Exit code: 0 passed, 1 a stage did not pass, 2 the run itself failed
  (whatever results there are stay on the shield's Pi).
- The bus is cut on every way out, also on a signal. If the script is killed outright, the guard cuts at the deadline.

## By hand

```bash
python3 spotter_bus.py on --minutes 30
python3 spotter_bus.py extend --minutes 15     # 15 min from now; 120 min in total at most
python3 spotter_bus.py off
python3 spotter_bus.py release                 # before bench-supply work
python3 spotter_bus.py restore                 # bridge back to the schedule it had before the first `on`
journalctl -u shield-bus-guard -n 50           # what the guard did
```

## To prove on the bench before the first unattended run

Results of 2026-12-22 are on an empty bus (about 0 A), voltages from the Spotter's console; log lines in
`docs/design-review/qe/S12_PR44_bus_cutoff_20261222.txt`; same behaviour on v2.16.11-3, log lines in
`S12_PR44_bus_cutoff_v2.16.11-3_20261222.txt` beside it. The 2026-12-23 lines are
in `S12_bus_cutoff_1dfe1c5_20261223.txt`. Repeat all of it after a Spotter firmware change.

- [x] `on --minutes 5`, then leave it: the guard halts the Pi and cuts the bus. *Empty bus: 23.9 V to 1.05 V within 10 s of
      switching off, 0.63 V after 60 s. 2026-12-29 with nereus004 on it: Pi halted before the cut, and halted again when the
      commit's 120 s booted it; off (15 mA) 5-9 s after the command; the
      cut now waits at least 15 s and then for the bus current to show the Pi off, 60 s at most*
- [x] The guard still cuts with the SSH session killed (2026-12-23, empty bus)
- [ ] The guard still cuts with the shield's Pi hung
- [x] Reboot this Pi during a run: the bus is cut when it is back (2026-12-23, empty bus: cut started 39 s after boot, bus
      off 3 min after the reboot command)
- [x] The bridge accepts and holds `sampleIntervalMs 5400000`, and a scheduled wake ends with the Pi halted. *Accepted; the
      schedule survived a Spotter `reset` (checked on v2.16.8 only); the 19:30 UTC wake lasted 120 s
      and ended by itself. 2026-12-29: in the 21:00 UTC wake the guard halted nereus004 36-47 s after bus on, 73 s before bus off*
- [x] Turn `allow_send` on after the guard has started, then let a run go long: it is cut (2026-12-22)
- [ ] `restore` returns the bridge to its earlier schedule, and the Pi was shut down cleanly. *Schedule read back right
      (2026-12-23, `--always-on`); Pi shutdown still open*
- [x] How long the cut takes: 131 s from the guard's "cutting the bus" line (which comes up to about
      7 s after the deadline) and 130 s from `off` (2026-12-22). Halting a Pi will add to it

**Silent console (open).** After one of three reboots of nereus000 on 2026-12-23 the Spotter printed nothing
(it still took a `reset`), cause unknown. The guard then can't confirm a cut. So don't reboot nereus000 while a shield is on the
bus, and before a run check that the console log has fresh lines. `reset` and then
the USB hub reset brought it back, with nothing on the bus. The hub reset alone is not tried yet, so try it first:

```bash
lsusb                                                  # the hub 1a40:0101 must be bus 001 device 002
sudo python3 -c "import fcntl,os; fcntl.ioctl(os.open('/dev/bus/usb/001/002',os.O_WRONLY),0x5514,0)"   # USB reset
```

No fresh console lines after 1 min: `echo reset > ~/spotter_logs/SPOT-33507C/cmd.txt` restarts the Spotter; wait 90 s, then
reset the hub again. Once the console prints, `sudo systemctl reboot`: the hub reset breaks LTE.

Then check for fresh console lines again: that last reboot is the step that silenced it before. None: start over.

The guard still sends its cut to a silent console, without a read-back; `status` then says NOT CONFIRMED. It sends it again
after 1 min if the monitor did not report every line as sent, otherwise after 30 min, and shuts the shield's Pi down in
between. Tested on the simulated Spotter only: whether a silent Spotter takes `bridge cfg` lines is not known.

With a shield on the bus, first shut the shield's Pi down over SSH
(`ssh pi@<shield Pi IP> sudo -n systemctl poweroff`), because `reset` power-cycles the bus. Then do the steps above.
Take the bus as on until the console is back.

Not covered: the bus stays on while this Pi, the monitor or the guard service is down, or while the disk is so full that
the monitor cannot log. If the guard restarts and the state file is gone too, it no longer knows about the run.

Tests, on a Mac or on Linux: `bringup/bench/tests/run_all.sh` runs the bench and app tests in 8 parallel groups (17 s on
the Mac); it must end with `OK: ran N of N tests` (124 on 2026-12-26). One test is skipped where Node.js is not installed.
One after another: `python3 -m unittest discover bringup/bench/tests`. On a Mac, `tests/mac_standin.py` stands in for the
boot clock, the boot ID and the `timeout` command, in the tests only: the guard itself still needs Linux.
