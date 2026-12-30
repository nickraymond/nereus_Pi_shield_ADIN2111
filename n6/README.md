# The shield on an OpenMV N6

Port of the Pi work to the OpenMV N6 camera board, so the shield can stack onto it. The Pi version stays the reference: same
board, same neighbour, same numbers to beat (`docs/design-review/bristlemouth_0037.md`).

| File | What |
|---|---|
| `lib/adin2111.py` | ADIN2111 driver, generic SPI with CRC. MicroPython on the N6's stock firmware, nothing flashed |
| `lib/shield.py` | the pins, and switching the ADIN2111 on and off in the safe order |
| `lib/bcmp.py` | Bristlemouth heartbeats and echo messages, enough to test a link; not a Bristlemouth stack |
| `lib/bench.py` | speed and loss with a fixed number of messages in flight |
| `first_light.py` | the first test: chip, speed inside the chip, link, echo to the neighbour |
| `tests/` | the same code on a simulated chip (`test_n6.py`), and against Sofar's bm_sbc (`veth_test.py`) |

## First test: wiring

Shut the Pi down and see the bus off before taking it off the shield. Nine short jumper wires (10 cm or less). Shield pin = Raspberry Pi header number.

| Shield pin | N6 | Signal | | Shield pin | N6 | Signal |
|---|---|---|---|---|---|---|
| 19 | P0 | MOSI | | 22 | P6 | ~INT |
| 21 | P1 | MISO | | 18 | P14 | ~RST |
| 23 | P2 | SCK | | 16 | P13 | ADIN power |
| 24 | P3 | ~CS | | 20, 25 | GND, GND | ground |

- The N6 runs from its own USB cable. **Leave shield pins 2 and 4 (5 V) empty**: the shield would feed its 5 V into the N6
  beside the USB's. Pins 1 and 17 (3.3 V) also stay empty: only the I2C parts need them, later.
- The shield runs from the bus on J10. J9 and J10 share one 24 V rail: never two supplies at once.
- Wire with the bus cable out of J10. The ADIN2111 stays off until the script switches it on (R43 pulls its power switch low).
- With a meter, before the bus cable goes back in: shield pins 20 and 25 beep to TP23 (counting pins from the wrong end or side fails
  this), and the N6's GND does not beep to shield pins 2 and 4.

## Run

**Hold the bus on first**, on the Pi that runs the Spotter's console (`bringup/bench/README.md`), and start only once it says the bus is on:

```
python3 bringup/bench/spotter_bus.py on --minutes 30
```

The Spotter's own schedule switches the bus on for 2 minutes only; the test takes about 4. The N6 lives on USB, so when the bus goes off in the
middle its pins stay high into an unpowered ADIN2111. The test checks for that about every 250 ms, switches its pins off and says
"the shield lost power", but that is the safety net, not the plan. Your own scripts: `try` / `finally: shield.off()`, and `ADIN2111.check()`.

```
mpremote mount n6/lib run n6/first_light.py
```

It stops at the first failure with the reason, and leaves the ADIN2111 off. It writes nothing to the N6.

## Tests without hardware

```
python3 n6/tests/test_n6.py                                # also runs under micropython
bm/build.sh ~/bm_sbc_build && sudo python3 n6/tests/veth_test.py ~/bm_sbc_build
```

2026-12-30: 16 of 16 under CPython and MicroPython 1.28 (unix); against bm_sbc the whole of `first_light.py` passes and Sofar's node
lists the N6 as a neighbour. Speeds printed there are the computer's, not the N6's. **Never run on an N6 yet.** To confirm there:
the SPI clock really is 25 MHz (firmware divides 200 MHz), INT is high while the ADIN is held in reset (the power check in
`shield.py` relies on it), and the Python loop keeps up with the chip's 8 kB receive buffer.
