# Bench bring-up: Nereus Pi Shield ADIN2111

Code for bringing up the 20 boards from the JLC order of 2026-12-04, one at a time, on a Raspberry Pi
Zero 2 W. The plan behind it (stages, limits, external hardware, decisions):
[bench bring-up plan](https://claude.ai/artifact/Yaewt9GDD5PRaENTVAQNJk). Pins and nets come from the
production netlist (`Nereus_Pi_Shield_Adin2111/production/netlist.ipc`); `shieldtest/pins.py` lists them.

```
bringup/
  GETTING_STARTED.md      customer guide: each test's setup, command and expected result
  probe.html              stage 0 tracker: open in a browser, type readings, Export JSON
  pi/config.txt.snippet   lines for the Pi's config.txt (overlays, pin states at boot)
  pi/adin2111-shield-overlay.dts   device tree for the kernel's adin1110 driver
  pi/setup_host.sh        prepare an SD card's Pi as the test host (packages, overlay, config.txt)
  pi/build_adin_modules.sh   build adin1110 / adin1100 modules when the kernel lacks them
  shieldtest/             the runner (python3 -m shieldtest)
    data/probe_points.json   stage 0 rows (one source for probe.html and stage 0)
    data/limits.json         every pass limit with its source
    hw/                   ADIN raw SPI + CRC8, INA232, ADS1115, GPIO/PWM/shell, simulated board
    stages/               s0_probe ... s12_loopback
  tests/                  unit tests on the simulated board
```

## Stages

| Stage | What | Bench |
| --- | --- | --- |
| 0 | Manual checks (probe.html): look over the J1 joints, then 5 voltages at first power without the Pi (VBUS, 3V3, 1V8, 5V_PI, J1 pin 1 ~0 V), the supply's current, then the Pi on the shield | meter, supply |
| 1 | SPI and ADIN2111: reset, PHY_ID at 1/10/25 MHz with CRC, 1000-read soak, kernel MAC + PHY drivers; D8 (ADIN PWR) lit (a look) | |
| 2 | INA232 on I2C0, VBUS and current vs the stage 0 readings, ADIN power signature, I2C3 pull-ups, BME280 on Qwiic J3 (`--no-qwiic` without one) | BME280 breakout on J3 |
| 3 | ADS1115: AIN1 open and with the J8 plug, ALERT/RDY on GPIO4, AIN0 idle | J8 plug |
| 4 | MP6550: forward / reverse / brake / coast / PWM, VISEN and input current | 22 ohm on J7 |
| 5 | TPS26621: on/off step, 20 toggles, optional overload (`--overload`) | 1 kohm on J5 |
| 6 | BM link to a Spotter: carrier, Bristlemouth frames, errors; `--setup a` on J9, `b` on J10 | Spotter |
| 7 | Ethernet against NS-REF, short cable: ping, iperf3 TCP/UDP, errors, SQI; the port LED is switched on and the operator says if it blinked while the other port's stayed dark (`--no-led` to skip) | NS-REF, cable |
| 8 | Same on the 30 m spool, plus the cable's voltage drop | spool |
| 9, 10 | Camera node, Spotter in the loop: system tests, not written yet (skip) | |
| 11 | Link budget: per port (`--setup`) and cable (`--cable-m`), ping, TCP each way, highest UDP rate at <= 0.1 % loss and >= 95 % arrived, SQI; recorded, no limits; UDP one way, DUT to NS-REF, received rate saved; rows to `link_budget.csv` | NS-REF, cables |
| 12 | Speed Pi to ADIN2111 with each port looped back inside its PHY (PCS loopback): one way, echo, both ports at once. Not a cable test | nothing; no cable on J9 / J10 data |

The runner stops at the first stage that does not pass. `--continue` goes on past a FAIL or a missing
reading, never past an ABORT (over-current or Ctrl-C / SIGTERM). The bench supply's current limit is the
protection; the INA232 is sampled at about 10 Hz, also while ping, iperf3 and tcpdump run, and aborts a stage
above its ceiling (`limits.json` `ceilings_a`); every stage ends with the payload off and the motor asleep.
A `--sim` dry run keeps its data under `<data root>/sim/` unless `--data` is given, and readings it writes are
tagged simulated, so a real run never accepts them.

Stop any running Bristlemouth process (`bm/`) before a shieldtest run: stages 1 and 2 hand the chip to
spidev and back, and stages 7, 8 and 11 turn kernel IPv6 back on for their link-local tests (rerun
`bm/adin_ifaces.sh` afterwards).

## Power and wiring rules

- Power enters at **J9 (BM2)**: the INA232's shunt R8 is on that port only. J9/J10: pins 3-4 +, 1-2 -.
  Check every GH lead and BM cable pin for pin before first use; stock GH cables are often reversed.
- Never plug USB power into the Pi while the shield feeds it. J15 pin 1 is the Pi's 5 V: a USB-UART
  connects GND / TX / RX only.
- Supply limit: 100 mA for stage 0b, 400 mA from 0c on, 600 mA for stages 7a/8a/11a (two Pis), 1.5 A only
  for the stage 5 overload step.
- The ADIN stays powered from boot (config.txt `gpio=23=op,dh`). Nothing here switches it off.

## Host Pi, once per SD card

1. Raspberry Pi OS Lite (64-bit) on the Zero 2 W, Wi-Fi and SSH on, hostname `shieldhost` (NS-REF's Pi:
   `nsref`). Clone this repo on it.
2. `sudo bringup/pi/setup_host.sh` (shows the config.txt lines and asks), then reboot.
3. If it reports a missing module: `sudo bringup/pi/build_adin_modules.sh`.
4. Dry run without a shield: `cd bringup && python3 -m shieldtest run --board NS-01 --sim --auto-answer --from 0 --to 8 --skip 6 --peer pi@nsref`
5. NS-REF's Pi gets the same image. From the DUT Pi, `ssh pi@nsref true` must work without a password
   (`ssh-copy-id`), because stages 7-8 start iperf3 there.

### Ready before the boards land

- [ ] `python3 -m unittest discover tests` passes (also on the Mac)
- [ ] Host image: setup_host.sh run, overlay compiled, `modinfo adin1110` and `modinfo adin1100` both OK
- [ ] Dry run (step 4) passes on the Pi
- [ ] probe.html opens on the bench laptop or phone

## Running a board

Run as root on the DUT Pi (GPIO, SPI, sysfs), from `bringup/`:

```bash
sudo python3 -m shieldtest run --board NS-07 --from 1 --to 5          # repeat run, stages 1-5
sudo python3 -m shieldtest run --board NS-01 --from 1 --to 5 --detailed --overload   # unit 1
```

Stage 0 first: fill probe.html for the board, Export, copy the file to the Pi, then
`python3 -m shieldtest import-probe --board NS-07 NS-07_probe.json` and `run --from 0 --to 0`. Stage 0b
happens before the Pi is stacked on the shield.

**Bench input.** When a stage needs the bench (a meter reading, "fit the J8 plug") it prints

```
WAITING S3_j8_plug_on: Fit the J8 test plug (pins 1-2 shorted: wiper to 3V3)
        answer (from bringup/): python3 -m shieldtest record --board NS-07 --key S3_j8_plug_on --value <done>
```

and waits (default 1 h). On a terminal it reads the answer from stdin. An agent runs the stage in the
background with `--no-tty` (for example `nohup sudo python3 -m shieldtest run --board NS-07 --no-tty
> run.out 2>&1 &`), relays the prompt to Nick, and answers from a second SSH call with
`python3 -m shieldtest record`; `python3 -m shieldtest pending --board NS-07` shows what is being waited for.
GPIO outputs are set with the `pinctrl` CLI, so they hold their level after the runner exits; the runner
puts the board in its safe state (payload off, motor asleep, PWM off) at start, at end and on SIGINT/SIGTERM.

### Unattended runs (`--fitted`)

For runs with nobody at the bench (power switched through the Spotter bus from a Pi; Nick 2026-12-22): the
22 ohm load on J7, the 1 kohm load on J5 and the J8 plug stay on the board, and `--fitted` stops stages 3-5
asking for them. Stage 3 can't read AIN1 open or see the plug come off, so those two are recorded
"not tested", as is stage 1's look at D8 (`S1_d8_lit`), and the stage's note lists them; they never count as passed. In latest.json a
failed check stays open (`open_failed`, stage FAIL) until a later run checks it and it passes, so neither a
`--fitted` run that leaves it out nor an ERROR run that never reaches it clears it; a "not tested" never
replaces a measured value, the summary's `not_tested` column lists
them, and a board with untested checks in stages 0-5 doesn't become a golden board. Any question a `--fitted`
run would have to ask (stages 6-8 wiring, the stage 7 LED) ends that stage NEEDS_INPUT at once. `--fitted` refuses `--detailed`
and `--overload`, which need a person. Each new board's first power is still on a current-limited bench
supply with the stage 0 readings. Q12 (supply current with the Pi on, mA at the bus) can come from the
Spotter's power readings: `record --board NS-0x --key Q12 --value <mA> --source "spotter console"`; `--source` takes only stage 0 ids and finite numbers >= 0; the
source is kept in manual.json and named in stage 2's current check.

### Nothing on the board (`--bare`)

For a board that nobody can reach: no loads, no J8 plug, nobody asked. Stage 3 reads AIN1 open and the ALERT pin,
stage 4 drives the bridge both ways and wants no load current, stage 5 switches the payload output and wants no
current step. Every check that needs a load or the plug is recorded "not tested", with the same rules as above.
It excludes `--fitted`, `--detailed` and `--overload`.

### Order on the bench

Nick's scope (2026-12-20): a detailed bring-up on unit 1, then the same app with no edits on units 2 and
3; once 3 boards pass with no issues, the limits freeze and units 4-20 get the repeat run.

1. Look over the J1 joints for bridges (a J1 bridge draws no current until the Pi is on). Then the two checks at the top of
   probe.html: ohms between TP22 and TP23 and between TP7 and TP13, and the cable's polarity. Stage 0b by hand (first power, no Pi); stack the Pi; 0c. Import the probe file.
2. Plug the BME280 breakout into J3, then `run --from 0 --to 5` (`--detailed --overload` on the first boards;
   `--detailed` asks for a room thermometer reading).
3. Stage 6 (when a Spotter is on the bench), both ports: power off, Spotter to J9, power on,
   `run --from 6 --to 6 --setup a`; power off, Spotter to J10, power on, `run --from 6 --to 6 --setup b`.
4. Stages 7-8, setup a: bench to DUT J9, `run --from 7 --to 8 --setup a --peer pi@nsref`; the runner asks
   for NS-REF on DUT J10 (short cable, then the spool; NS-REF reboots between).
5. Setup b: power off, bench to NS-REF J9, NS-REF J10 to DUT J9 with the short cable, power on,
   `run --from 7 --to 7 --setup b --peer pi@nsref`; power off, spool in place of the cable, power on,
   `run --from 8 --to 8 --setup b --peer pi@nsref`.
6. `python3 -m shieldtest report`.

## Logs and the results table

Everything goes to `~/NereusData/nereus_Pi_shield_ADIN2111/bringup/` on the Pi (`--data` or
`$SHIELDTEST_DATA` to move it; data stays out of git): per board `manual.json` (bench readings),
`latest.json`, and one folder per run with `events.jsonl`, `measurements.csv`, `power.csv`,
`results.json`, dmesg, tcpdump and iperf3 output. `shieldtest report` writes `summary.csv` and
`summary.html`: one row per board, each stage's status (stages 6-8 once per setup: 6a / 6b, 7a / 7b,
8a / 8b, blank when that setup hasn't run), the key metrics, and the golden values (median of
the first 3 real boards that pass stages 0-5) with deviations outlined. Copy the folder to the Mac with
`rsync -a shieldhost:NereusData/nereus_Pi_shield_ADIN2111/bringup/ ~/NereusData/nereus_Pi_shield_ADIN2111/bringup/`.

## Checked and not checked

Checked off the hardware: unit tests on a simulated board (frame format and CRC against the kernel
driver, every stage passing, and injected faults each caught: wrong chip ID, CRC errors at 25 MHz, Generic
PHY, missing INA232, stuck I2C3, missing BME280, a port LED that won't enable, a dark J10 in stage 6, open motor, dead payload switch, over-current abort, a short in the probe
readings, NS-REF unreachable, slow link); the overlay compiles with dtc; probe.html's pass rules match
stage 0's (run under node). Run on board 0037 with a Pi Zero 2 W on 2026-12-29
(docs/design-review/bringup_0037.md): stages 1, 2 without the Qwiic sensor, 3-5 with nothing fitted, and 12. That covers the
driver hand-over, pinctrl, the PWM chip, the module build, the INA232 layout and the ALERT/RDY pin. Not yet run on a board:
anything with a load, the J8 plug or a BME280, and stages 6a, 7, 8 and 11 (6b passed on 0037, docs/design-review/bristlemouth_0037.md). The port-LED registers (DIGIO_PINMUX and LED_CNTRL,
from ADI's register header in bm_core) work on 0037: Nick saw D9 (BM1) and D10 (BM2) show looped-back data. D9 was also seen with
a cable link.
