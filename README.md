# nereus_Pi_shield_ADIN2111

A Raspberry Pi Zero 2W shield built from a copy of the Sofar Bristlemouth mote:
ADIN2111 two-port 10BASE-T1L with PoDL, powered from the bus, 5 V for the Pi,
a 24 V payload port, and the Sofar mote's power path unchanged except the payload load switch (D17) (~20 W absolute
max, 890 mA per port inductor at 24 V; 50 W in a later revision). Potted.

Claude Code does the schematic capture, up to a design-review package. Nick
reviews, lays out, routes and brings up the board.

## Status (2027-01-01)

The Pi bring-up is paused at a stopping point, tag `pi-bringup-2027-01-01`. One board (0037) has been run, on its BM1 port.

| | |
| --- | --- |
| Works on board 0037 | Pi powered from the shield, ADIN2111 over SPI, port LEDs, Bristlemouth to a Spotter at 9.2 Mbit/s each way over 20 m, overnight soak |
| Passes with nothing connected, load checks open | ADC, motor driver, payload switch |
| Not tested | BM2 data, Qwiic sensor, Ethernet between two boards, cables over 20 m, the other 19 boards (held back: low resistance on the 24 V rail) |

Full list, and how to return to this point: `docs/TRACKER.md`, sprint S12.

## Test a board on your own Pi

Follow [bringup/GETTING_STARTED.md](bringup/GETTING_STARTED.md): Pi set-up, one command per test, and what a good board shows. **Measure the
board before its first power, as test 0 says.** The guide has been followed on a Pi that was already set up. Its install steps also ran on a clean Raspberry Pi OS Lite image (2026-12-24) under emulation, not yet on a
freshly flashed card with a shield.

To try the test app without a board, on any computer with Python 3:

```bash
cd bringup && python3 -m shieldtest run --board 0037 --sim --auto-answer --from 0 --to 5
```

Bristlemouth on the Pi: [bm/README.md](bm/README.md).

## Folders

```
Nereus_Pi_Shield_Adin2111/   live KiCad 10 project, the board ordered at JLC — open Nereus_Pi_Shield_Adin2111.kicad_pro
bringup/                     board tests: customer guide, test app, Pi set-up, unattended bench runs
bm/                          Bristlemouth on the Pi over the ADIN2111
docs/                        spec, tracker, design log, power-path study
docs/JLC_ORDER_2026-12-04.md first build at JLC: PCB/PCBA settings, stackup, inventory parts, rotations
docs/design-review/          ERC, netlist, PDF and the review package
tools/                       check script and helpers
pi-shield-checklist.html     shared visual view of docs/TRACKER.md (open in a browser)
```

Main holds this board and its production files only (Nick, 2026-12-04). The mote and UrchinCam reference designs,
`Archive/`, `experiments/`, `Outlines/` and the project's `history/` and `layout_ref/` are in git history: tag
`archive/main-before-slim-2026-12-04`.

## License

[Creative Commons Attribution-NoDerivatives 4.0 International](LICENSE) (CC BY-ND 4.0), the license of the Bristlemouth mote board this
shield is based on, as cited on the schematic's cover sheet. In short: you may share this repository unchanged, also commercially, with
credit, a link to the license and the notices kept. You may change it for your own use, but not share the changed version. The `LICENSE` text decides.

Credit: "Nereus Pi Shield ADIN2111 by Nick Buemond, derived from the Sofar Bristlemouth mote 000639-AB, CC BY-ND 4.0".

It covers only what Nick Buemond has the right to license, on main from the commit that added it. The board is a changed version of Sofar's
mote. The mote design stays Sofar's. Sofar's CTO agreed to sharing this version, as Nick Buemond reported on 2027-01-01 (`docs/SOFAR_QUESTIONS.md`, Q8).

Trademarks and the work of others keep their own terms, including:

- the Bristlemouth name and logo (trademarks of Sofar Ocean Technologies, Inc.) and the Creative Commons logo;
- Sofar's symbols and footprints: `BM_Mote_000639-AB-altium-import.kicad_sym` and `mote.pretty/`;
- KiCad's stock symbols, footprints and 3D models (CC BY-SA 4.0 with KiCad's exception for designs that use them);
- part makers' and library sites' files inside the KiCad project and its STEP model: 3D models, a Taiyo Yuden SPICE model, Ultra Librarian
  symbols, the TPS62840 symbol;
- `urchin.kicad_sym` and `urchin.pretty/`, from the UrchinCam project;
- `bringup/pi/patches/`, a change to the Linux adin1110 driver: GPL-2.0 or BSD-2-Clause, like the driver;
- `bm/patches/`, changes to Sofar's bm_sbc and bm_core: no license file was found in either on 2027-01-01;
- the reference designs in the archive tags.

## Working on it

- Agents: start with `CLAUDE.md`, then `/agent-entry`.
- People: `docs/TRACKER.md` shows where things stand; `docs/SPEC.md` says what
  we're building and why.
- Close KiCad before an agent edits the project.
