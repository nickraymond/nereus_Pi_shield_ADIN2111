# QE review: PR 59, round 1

**Verdict: CHANGES REQUESTED** (1 MAJOR, 2 MINOR, 3 NIT)
Reviewed commit: `c17aca60fa7d5348bb8e304ebae2ac95991915e1`, base main `a1348c8`. Read-only; nothing run on an N6, shield or Spotter.

**Wiring can go ahead as drawn. Do not run `first_light.py` until the bus is held on for the whole test (finding 1).**

## Points asked
1. **Wiring table and picture: right.** Each signal was traced from J1 to U1, U2/U3 or R1 in `production/netlist.ipc`. In the picture I counted the
   pads from pin 1: all nine wires and the 5 V box (pins 2, 4) are on the right pads, and the view is correctly mirrored for the underside.
   P0-P3, P6, P13 and P14 exist in MicroPython's OPENMV_N6 pin file, with P0-P2 on SPI2. P13/P14 are otherwise only UART7.
2. **Pin directions and order in `shield.py`: right.** Power goes on with CS, RST, SCK and MOSI low. CS goes high after power and before RST. With SPI
   mode 0, MicroPython pulls MISO down, which agrees with the SPI_CFG0 = 0 strap. `off()` drops power last, and runs after a failure or Ctrl-C.
   The transmit level is limited to 1.0 V by strap and by register. The gap is power lost during a run: finding 1.
3. **Registers: right.** Headers, CRC, MDIO, frame sizes, TX space, CONFIG2, interrupt bits and SQI limits match Linux's `adin1110.c` / `adin1100.c`;
   counters, buffer sizes, loopback and LED bits match ADI's headers. I checked against those files, not the simulator.
4. **Wrong PASS: possible** in step 2 (finding 2), and in the last step if the shield loses power (finding 1).

## Findings
| # | Severity | Finding | Evidence | Suggested fix |
|---|---|---|---|---|
| 1 | MAJOR | If the bus goes off during a run, the N6 (on USB) keeps CS and RST high into the unpowered ADIN. That is what `shield.py` says must never happen. On the Pi this could not occur, because the Pi lost power too. It is likely here: a scheduled bus window lasts 2 minutes and the test takes longer (80 s of echo steps + 60 s + the rest). The README does not say to hold the bus on. The driver usually does not notice: an all-zero reply has a valid CRC (CRC-8 of zeros is 0). | Simulated bus loss 1 s into a 6 s run: no error, CS and RST high for the remaining 5 s, and only 2 of 11,970 messages (0.017 %) counted as unanswered, because sending stops too. In the last step that gives `echo PASS` and `ALL PASSED` with the shield dead for up to a minute. | README: hold the bus first (`spotter_bus.py on --minutes 30`) and start only then. Code: in `bench.run` and the waiting loops, check `PHY_ID` at least once a second; if it is wrong, call `off()` at once and say "the shield lost power". Add a test. |
| 2 | MINOR | "inside PASS" ignores lost frames: one good frame is enough. The last echo check would also pass with 0 sent. | Simulated chip dropping every second frame: 50 % unanswered, `inside PASS`. `first_light.py` `inside()`, `echo()`. | Apply the 1 % limit in `inside`, and require `ok > 0` in the final echo check. |
| 3 | MINOR | If the chip can't be found at 12.5 or 25 MHz, the script stops with an exception instead of continuing at the last clean speed. This is likely with jumper wires. | `sh.on()` is outside the `try` in `chip()`. Simulated: `AdinError`, no result for step 1. | Move it inside the `try`. |
| 4 | NIT | The chip's own error counters are printed under PASS but never judged. | `echo()` | Say so in the line, or fail on CRC and PHY errors. |
| 5 | NIT | The picture depends on which side of the board is viewed. | `first_test_wiring.png` | Before connecting the bus, beep pins 20 and 25 to TP23, and check that the N6's GND has no path to pins 2 and 4. |
| 6 | NIT | The README does not say that nereus004 must be shut down before the Pi comes off the shield. | `n6/README.md`, "Pi off the shield" | Add "shut down first, bus off". |

## Checks
- `test_n6.py` 11 of 11 under CPython; `veth_test.py` passes against Sofar's bm_sbc, rebuilt here. No MicroPython here, so not run under it.
- Pages load, no KiCad file changed, repo `git status` clean.

## Could not verify
- Anything on hardware. In particular: INT staying high during reset (a wrong guess gives a false "no power", not harm), the real SPI clock,
  and Python's speed. How much current would flow into an unpowered ADIN, or whether it would damage it.

**Round 2 needed** for finding 1. Do not merge at c17aca6.
