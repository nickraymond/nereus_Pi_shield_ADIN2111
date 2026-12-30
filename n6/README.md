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

Pi off the shield. Nine short jumper wires (10 cm or less). Shield pin = Raspberry Pi header number.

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

## Run

```
mpremote mount n6/lib run n6/first_light.py
```

It stops at the first failure with the reason, and leaves the ADIN2111 off. It writes nothing to the N6.

## Tests without hardware

```
python3 n6/tests/test_n6.py                                # also runs under micropython
bm/build.sh ~/bm_sbc_build && sudo python3 n6/tests/veth_test.py ~/bm_sbc_build
```

2026-12-30: 11 of 11 under CPython and MicroPython 1.28 (unix); against bm_sbc the whole of `first_light.py` passes and Sofar's node
lists the N6 as a neighbour. Speeds printed there are the computer's, not the N6's. **Never run on an N6 yet.** To confirm there:
the SPI clock really is 25 MHz (firmware divides 200 MHz), INT is high while the ADIN is held in reset (the power check in
`shield.py` relies on it), and the Python loop keeps up with the chip's 8 kB receive buffer.
