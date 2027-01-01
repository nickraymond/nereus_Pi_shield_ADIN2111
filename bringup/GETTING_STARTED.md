# Getting started: test your Pi Shield ADIN2111

This page shows how to rerun the board's bring-up tests yourself, on your own bench. Each test has the
same layout: what it checks, how to set up the bench, the one command to run, and what a good board shows.
The test app is `shieldtest`, in this folder (`bringup/`). Every test ends with a line such as
`-- Stage 3: PASS`; anything else (`FAIL`, `ERROR`, `NEEDS_INPUT`) names the check that failed. `ABORT` means the board drew
more current than that test allows, or you stopped the run with Ctrl-C: either way the app has already
switched the outputs off. After an over-current `ABORT`, switch the supply off and
look over the board before you run anything else.

The full reference (all options, logs, the results table) is in [README.md](README.md).

## What you need

| Item | Used for |
| --- | --- |
| Raspberry Pi Zero 2 W with a 40-pin header, and a microSD card | runs the tests (the "host Pi") |
| 24 V bench supply with a current limit | powers the shield through BM2 (J9) |
| Multimeter | test 0 |
| Bristlemouth cable for J9, pin-checked (pins 3-4 +, 1-2 -) | power and data |
| 22 ohm, 2 W resistor for J7 (motor port) | test 4 |
| 1 kohm, 1 W resistor for J5 (payload output; 24 V across it is 0.58 W, too hot for a 1/4 W part) | test 5 |
| J8 plug with pins 1-2 shorted | test 3 |
| Adafruit BME280 breakout and a Qwiic cable, on J3 | test 2 |
| Optional: a second shield + Pi ("reference board", hostname `nsref`), a short cable and a 30 m cable | tests 7, 8, 11 |
| Optional: a Sofar Spotter | test 6 |

**Safety rules.** The bench supply goes into J9 only. A Spotter may feed the board instead, at J9 or J10 (test 6, or
any test with `--power-bm1`): **disconnect the bench supply first**. J9 and J10 share one power rail, so never connect both supplies. Never plug USB power into the Pi while the shield powers it. Check
every Bristlemouth cable pin for pin before first use: a reversed cable shorts the bus. Keep the supply
limit low: 100 mA for the first power without a Pi, 400 mA with the Pi, 600 mA with two boards.

## Set up the host Pi (once)

1. Flash Raspberry Pi OS Lite (64-bit) with Wi-Fi and SSH on, and the hostname `shieldhost`. Then on the Pi:
   ```bash
   sudo apt-get update && sudo apt-get install -y git
   git clone --depth 1 https://github.com/nickraymond/nereus_Pi_shield_ADIN2111.git
   cd nereus_Pi_shield_ADIN2111
   ```
2. `sudo bringup/pi/setup_host.sh`. This installs packages, builds the device-tree overlay, and adds the
   lines in `pi/config.txt.snippet` to `config.txt` after asking. If iperf3 asks to start as a daemon, answer no. Then `sudo reboot`, log in again and
   `cd nereus_Pi_shield_ADIN2111`.
3. Step 2 usually ends with `MISSING adin1100`: Raspberry Pi OS comes without that driver. Then build it: `sudo bringup/pi/build_adin_modules.sh`, then reboot and `cd` as in step 2.
4. Only for tests 7, 8 and 11: set up the reference board's Pi the same way (steps 1-3) with the hostname
   `nsref`, then from the host Pi run `ssh-copy-id pi@nsref` once. `ssh pi@nsref true` must return with no
   password prompt.
5. Check the install without a shield: `cd bringup && python3 -m shieldtest run --board 0037 --sim --auto-answer --from 0 --to 5`.
   Every stage should show `PASS`. `--sim` uses a simulated board and saves its results apart from real ones.

Each board has a label with four digits, such as `0037`. Use yours in place of `0037` in every command. Run the tests on the
Pi, from `bringup/`, with `sudo`. When a test needs you, it prints `WAITING <key>: <what to do>` and waits.
Type the answer at the prompt: `done` after an action, `yes` or `no` for a question, or the number for a
reading.

If nobody is at the bench or some parts are missing, these options keep the tests from waiting for a person. What they
leave out is recorded as `not tested`:

| Option | Use it when |
| --- | --- |
| `--bare` | nothing is fitted: no resistors, no J8 plug (tests 3-5 check what needs no load) |
| `--no-qwiic` | no BME280 on J3 (test 2) |
| `--power-bm1` | the power comes in at J10, for example from a Spotter. The power monitor can't see that current, so **nothing stops the test on over-current** |

For example, a bare board on a Spotter's cable at J10, with the bench supply disconnected:
`sudo python3 -m shieldtest run --board 0037 --from 1 --to 5 --bare --no-qwiic --power-bm1 --no-tty`

## The tests

### Test 0: first power (by hand, no Pi on the shield)

Checks: the power rails come up at first power, and nothing draws too much current.

Setup:
1. Look over the J1 header joints for solder bridges.
2. Supply off, nothing plugged in, meter in ohms (not beep), red lead on TP22 and black on TP23 (both on the
   underside): the reading must climb past 10 kohm. The same with red on TP7 and black on TP13 (J9 + and -).
   If either stays low, stop and don't power the board. Low with the leads swapped is normal (diode D2).
3. Check the cable with no board on it: supply at 24 V, limit 100 mA, find + and - at its loose end
   (don't let the probes touch), supply off. Seen with the parts side up and
   the opening of J9 toward you, - is on the left (pins 1-2) and + on the right (pins 3-4), as marked on the board.
4. With no Pi, feed 24 V into J9 with the supply limit at 100 mA. If the supply stays at its limit, switch it off:
   about 0.4 V points to a reversed cable, near 0 V to a short.
5. Open `probe.html` in a browser and type each reading:

| Reading | Where | Good |
| --- | --- | --- |
| Q2 supply current | supply display | 0-50 mA |
| Q3 VBUS | TP22 to GND (TP23) | 23.8-24.2 V |
| Q4 3V3 | TP20 | 3.20-3.40 V |
| Q5 1V8 | TP21 | 1.75-1.85 V |
| Q6 5V_PI | TP38 | 4.95-5.28 V |
| Q14 J1 pin 1 | J1 pin 1 | -0.05-0.5 V |
| Q15 LED D8 (centre) | look | dark: type `ok` |

Then power off, fit the Pi, raise the limit to 400 mA, power on and fill in the last two:

| Reading | Where | Good |
| --- | --- | --- |
| Q11 Pi boot | seconds until SSH answers | 0-90 s |
| Q12 supply current, Pi idle | supply display | 40-120 mA |

Command: Export JSON from the page, copy the file to the Pi, then:
```bash
python3 -m shieldtest import-probe --board 0037 0037_probe.json
sudo python3 -m shieldtest run --board 0037 --from 0 --to 0
```
Expected: `-- Stage 0: PASS`.

### Test 1: ADIN2111 over SPI, and the ADIN power LED

Checks: the Ethernet chip answers on SPI at 1, 10 and 25 MHz with CRC, with no errors in 1000 reads. It also
checks that Linux sees two ports with the 10BASE-T1L PHY driver, and that the red centre LED D8 (ADIN PWR) is lit.

Setup: none (the Pi on the shield, 24 V into J9).

Command: `sudo python3 -m shieldtest run --board 0037 --from 1 --to 1`

Expected: it asks whether D8 is lit (answer `yes`). `S1_phy_id_*` read `0x0283BCA1`, `S1_crc_errors` = 0,
`S1_netdevs` = 2, `-- Stage 1: PASS`.

### Test 2: power monitor and Qwiic port

Checks:
- The INA232 reads the bus voltage within 1 % + 0.05 V of your Q3 reading, and the current within
  10 % + 10 mA of Q12.
- It records how much current the ADIN2111 adds when it runs (no limit; kept for comparing boards).
- The Qwiic port works: a BME280 on J3 reports a sensible temperature (10-40 °C), pressure (850-1100 hPa)
  and humidity (5-95 %).

Setup: import the readings of test 0 first (the test compares with them, and stops with `reference reading Q3 missing` without them).
Plug the BME280 into J3 before power-on. Without one, add `--no-qwiic` to skip that part.

Command: `sudo python3 -m shieldtest run --board 0037 --from 2 --to 2`

Expected: `S2_bme280_found yes`, the three BME280 values in range, `-- Stage 2: PASS`.

### Test 3: ADC

Checks: the ADS1115 reads the J8 input at about 0 V open and at 3V3 (within 50 mV of Q4) with the plug
fitted, and its ALERT/RDY pin toggles.

Setup: the J8 plug, when the test asks for it.

Command: `sudo python3 -m shieldtest run --board 0037 --from 3 --to 3`

Expected: `S3_ain1_open_v` under 0.05 V, `S3_ain1_plug_v` near 3.3 V, `-- Stage 3: PASS`.

### Test 4: motor driver

Checks: the MP6550 drives forward and reverse into 22 ohm, reads 74-110 mV on current sense, and reads about
0 in brake and coast; it also checks PWM.

Setup: the 22 ohm resistor on J7 (pins 1-2 OUT1, 3-4 OUT2).

Command: `sudo python3 -m shieldtest run --board 0037 --from 4 --to 4`

Expected: `S4_visen_fwd_v` and `S4_visen_rev_v` 0.074-0.110 V, `-- Stage 4: PASS`.

### Test 5: payload load switch

Checks: the payload output (J5) switches on and off from GPIO26 and draws the current expected into the
load, with no fault in 20 toggles.

Setup: the 1 kohm, 1 W resistor on J5 (pad 1 VBUS_OUT, pad 2 GND).

Command: `sudo python3 -m shieldtest run --board 0037 --from 5 --to 5`

Expected: `S5_toggle_faults` = 0, `-- Stage 5: PASS`.

Tests 1 to 5 in one go: `sudo python3 -m shieldtest run --board 0037 --from 1 --to 5`.

The fault pin reads low while the payload is off. That is normal: the switch chip holds it low in shutdown.

### Test 6: Bristlemouth bus with a Spotter, on both ports

Checks: the link comes up within 5 s, Bristlemouth frames arrive from the Spotter, and there are no receive
errors. It runs once per port.

Setup: power off. Connect the Spotter's Bristlemouth cable to J9 for setup `a`, or J10 for setup `b`, with no
bench supply, then power on. On J10 the power monitor can't see the current, so there is no over-current stop.

Command: `sudo python3 -m shieldtest run --board 0037 --from 6 --to 6 --setup a` (then `--setup b`)

Expected: `-- Stage 6a: PASS`, then `-- Stage 6b: PASS`.

### Tests 7 and 8: Ethernet to a reference board, short cable and 30 m

Checks: 1000 pings with no loss, TCP at least 6 Mbit/s each way, UDP loss of 0.1 % or less, no link errors.
Test 7 (short cable) also checks that the port's link LED works:
- The app switches the LED on.
- It asks whether that port's LED blinked while the other port's LED stayed dark: D9 (BM1, east) in setup
  `a`, D10 (BM2, west) in setup `b`.

Setup: a second shield on a second Pi, called the reference board, reachable as `pi@nsref` by SSH without a password
(`ssh-copy-id pi@nsref`).
- Setup `a` (tests BM1, J10): bench supply to your board's J9; cable from your J10 to the reference J9.
- Setup `b` (tests BM2, J9): bench supply to the reference J9; cable from the reference J10 to your J9.
  Wire it before power-on.
Test 8 is the same with the 30 m cable.

Command:
```bash
sudo python3 -m shieldtest run --board 0037 --from 7 --to 7 --setup a --peer pi@nsref
sudo python3 -m shieldtest run --board 0037 --from 8 --to 8 --setup a --peer pi@nsref   # 30 m cable
```
Then the same with `--setup b`. If you'd rather not look at the LEDs, add `--no-led`.

Expected: `-- Stage 7a: PASS` and `-- Stage 7b: PASS`, plus 8a and 8b.

### Test 11: link budget (speed against cable length)

Checks: how fast each port really is on each cable you have. It measures:
- ping round trip;
- TCP each way;
- the highest UDP rate, from your board to the reference board only, that loses 0.1 % or less and arrives
  at 95 % or more of the rate sent (the rate saved is the one received);
- retransmits, SQI (signal quality, 0-7) and link errors.

There is no pass limit: the numbers go into a table. 10BASE-T1L runs at 10 Mbit/s on the wire; frame, IPv6 and
TCP headers take several percent of that, so TCP always reads below 10.

Setup: as in test 7 (setup `a` or `b`), with the cable you want to measure.

Command, once per port and cable:
```bash
sudo python3 -m shieldtest run --board 0037 --from 11 --to 11 --setup a --cable-m 0.5 --peer pi@nsref
sudo python3 -m shieldtest run --board 0037 --from 11 --to 11 --setup a --cable-m 30 --peer pi@nsref
```

Expected: `-- Stage 11a: PASS`. It fails if no UDP rate down to 2 Mbit/s gets through, or if the ping or
either TCP run gave no result. Each run adds a
row to `link_budget.csv`, and the report gathers every row into one table.

**Why a reference board and not a loop cable from BM1 to BM2 on the same board.** A loop doesn't give a
true number, and it is not safe to plug in:
- Power: J9 and J10 carry the bus power on their data pairs (PoDL), so a loop cable joins the two ports'
  power. A cable with its pairs crossed puts VBUS straight onto GND. With both ports taken, there is also
  nowhere left to feed the board, and power entering J10 skips the power monitor.
- Speed: both ports share one SPI link and one Pi. Every frame crosses SPI twice, once out and once in, so
  the loop measures the Pi and SPI more than the cable.
- Routing: Linux delivers traffic between two of its own addresses internally unless each port sits in its
  own network namespace.

A reference board puts one Pi at each end, so the cable is the only thing shared.

### Test 12: speed inside the board (no cable)

Checks: how fast the Pi and the ADIN2111 exchange frames over SPI. Each port is looped back inside the chip, so
nothing reaches the connectors: a good result here says nothing about the transformer, the connector or a cable
(tests 7, 8 and 11 do).

Setup: 24 V into J9 as always; no Ethernet or Bristlemouth link on either port.

Command: `sudo python3 -m shieldtest run --board 0037 --from 12 --to 12`

Expected: `S12_p0_oneway_mbps` and `S12_p1_oneway_mbps` at 6 or more, `S12_*_corrupt` = 0, `S12_restored yes`,
`-- Stage 12: PASS`.

## Larger receive buffers (recommended)

At full speed the ADIN2111's standard 4 kB receive buffer can overflow. On board 0037 about 0.15 % of the messages were
lost that way or on the way out; with 8 kB it was about 0.04 %. With the shield on the Pi and test 1 passed:
```bash
sudo pi/build_adin1110_fifo.sh     # from bringup/
sudo reboot
cat /sys/module/adin1110/parameters/fifo_size    # after the reboot: 35668034
```
Run it again after a kernel update. `--remove` goes back to the standard driver.

## Port LEDs

The tests switch the port LEDs on by themselves: D9 (BM1) and D10 (BM2) are lit while their port has a link and blink
with its traffic. They go off at a restart, a chip reset and the end of test 12, until the next test sets them. To switch them on without a test: `sudo python3 -m shieldtest leds`.

## Results

```bash
python3 -m shieldtest report
```
This writes `summary.csv` and `summary.html` (one row per board, every test's status) and `link_budget.csv`
to `~/NereusData/nereus_Pi_shield_ADIN2111/bringup/` on the Pi. Each run also keeps a folder there with its
logs (`events.jsonl`, `measurements.csv`, `power.csv`).

## If a test fails

The failing check is named on the `FAIL` line, and its limit comes from `shieldtest/data/limits.json`. A
failed check stays failed in the results until a later run checks it again and it passes. Rerun one test
with `--from N --to N`, or keep going past a failure with `--continue`.
