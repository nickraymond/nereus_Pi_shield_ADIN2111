# Board 0037: first results on hardware (2026-12-29)

Shield 0037 with T2 taken off (its pads 3-4 were bridged with solder; Nick removed the bridge on 2026-12-28), on
nereus004: Pi Zero 2 W, Debian 13, kernel 6.18.65. 24 V into J9 (BM2), the Pi fed by the shield. Nothing on J3, J5, J7,
J8 or J10, nobody at the bench. Raw logs stay on the Pi in
`~/NereusData/nereus_Pi_shield_ADIN2111/bringup/0037/`; times are EST.

| Stage | Result | Key values | Log | Commit |
|---|---|---|---|---|
| Rails, no Pi (Nick, by hand, 2026-12-28) | in range | TP22 24 V, TP38 5.1 V, TP20 3.3 V, TP21 1.8 V; J1 pin 1 not read | |  |
| 1 SPI, ADIN2111 | PASS | PHY_ID 0x0283BCA1 at 1 / 10 / 25 MHz, 0 CRC errors in 1000 reads, ready in 53 ms, ADIN1100 driver bound from boot, D8 lit (Nick) | `12-31-50_s1-1` | 590de6b |
| 2 power monitor | PASS (`--no-qwiic`) | 23.96 V, 36.7 mA; references are the supply's setting (24 V) and display (0.03 A idle), not a meter | `12-33-46_s2-2` | 0880442 |
| 3 ADC | PASS, J8 plug checks not tested | AIN1 open ~0 V, ALERT toggles | `12-33-05_s3-5` | 0880442 |
| 4 motor driver | PASS, load checks not tested | VISEN 0.016 mV asleep, 9.7 mV awake with outputs off, +0.07 / +2.3 mV driven | `12-42-52_s4-5` | 701de99 |
| 5 payload switch | PASS, load step not tested | fault pin released 139 ms after switch-on, 0 faults in 20 toggles, VBUS >= 23.95 V | `12-42-52_s4-5` | 701de99 |
| 12 speed inside the chip | PASS | below | `12-43-16_s12-12` | 701de99 |

Rerun at 1dd756d after the QE fixes (`13-02-16_s4-5`, `13-02-41_s12-12`), all PASS: VISEN awake 9.7 mV, driven +0.07 / +2.3 mV; fault pin
released in 145 ms, slowest of 20 toggles 146 ms, VBUS >= 23.94 V also during the soft start; p0 9.83 one way / 9.81 echo,
p1 9.84 / 9.84, both together 4.94 each, nothing lost, chip restored. `setup_host.sh` run again: config.txt unchanged.

Power monitor against load (30 s averages): idle 23.970 V, 32.6 mA; four CPU cores busy 23.777 V, 124.7 mA; idle again
23.968 V, 33.5 mA. No throttling, 53 C at most.
Read by hand at 590de6b, no run log.

## Speed inside the chip (PCS loopback, 1514-byte frames, Mbit/s)

**Not a cable result.** Pi, SPI, MAC and the digital half of the PHY only. A 10 Mbit/s line carries at most 9.84.

| | one way | echo, each way at once | lost | corrupt |
|---|---|---|---|---|
| p0 (BM1) alone | 9.82 | 9.79 | 0 | 0 |
| p1 (BM2) alone | 9.82 | 9.79 | 0 | 0 |
| both flat out, p0 / p1 | 9.82 / 0.55 | 9.83 / 0.49 | 0 | 0 |
| highest rate both hold | 4.96 each | 4.95 each | 0 | 0 |

Both ports together can send about 10 Mbit/s in total: the ADIN2111 has one transmit FIFO for the host, shared by the
ports, and the kernel driver keeps one `tx_space` for both and wakes p0's queue first. Hand tests: p0 paced at
5 left p1 4.95; p0 paced at 2 left p1 7.88; p1 paced at 5 with p0 flat out left p1 nothing. Total stayed at 9.8-10.0.
These hand tests have no run log; the table's values are in `12-43-16_s12-12`.

## Bristlemouth (`bm/`)

Built on the Pi in about 2 min (`/tmp` is too small there: `bm/build.sh ~/bm_sbc_build`), `veth_chain_test.sh` 31 / 31.
`bm_sbc_multinode` ran 60 s on the real ports with no link: started, logged no errors, 2.8 % of one core, stopped cleanly.
First link to a Spotter later the same day: `bristlemouth_0037.md`. Logs: `~/NereusData/nereus_Pi_shield_ADIN2111/bm-2026-12-29/` on the Pi.

## What the board corrected in our code

- Overlay without a MAC address: adin1110 probe failed with -2. `setup_host.sh` now sets one from the Pi's serial number.
- adin1100 missing from the initramfs: Generic PHY at boot. Now loaded first (`pi/adin_load_order.sh`).
- `ethtool` forced mode clears the PHY type (1.0x0834), so no link comes up; stage 12 puts it back.
- ~PAYLOAD_FAULT is low while the payload is off and for the soft start after switch-on. TPS26621 (SLVSDT4): 750 us +
  573 us/nF x 220 nF (C59) = 127 ms. DESIGN D18 said dVdT was open; the ordered board has C59 on it (corrected there).
- MP6550 VISEN sits at 9.7 mV when awake with no load; the datasheet gives no offset figure. Its own limit is 20 mV for now; the other
  checks compare with it.

## Port LEDs

D9 (BM1): seen working by Nick at the bench, 10:07 AM Pacific, with the port in PCS loopback and half-second bursts of data each
second (LED_CNTRL 0x8E80 -> 0x8080, DIGIO_PINMUX 0x00FE -> 0x00F0). D10 (BM2): same run, seen
working by Nick at 10:16 AM. The data turns round inside the chip, so this proves the port logic, the LED and its wiring, not T1, T2 or the
connectors (T2 is off this board). D9 also seen green and blinking with a cable link to a Spotter (Nick, 10:52 AM).

LEDs on by default, checked on this board at 5803e4b: `shieldtest leds` takes both ports from 0x00FE / 0x8E80 to 0x00F0 / 0x8080, still so
after a link down/up; stage 12 PASS (`13-17-23_s12-12`) with both LEDs set during the run; `bm/adin_ifaces.sh` sets them and still
prints only the `--adin` line on stdout. The chip reset at the end of stage 12 clears the setting until the next stage or script sets it.

## Still needs hands

J1 pin 1 reading, meter check of the INA232, BME280 on J3, J8 plug, 22 ohm on J7, 1 kohm on J5, a second board
on J10, T2 back on for J9's data.
