# nereus_Pi_shield_ADIN2111

A Raspberry Pi Zero 2W shield built from a copy of the Sofar Bristlemouth mote:
ADIN2111 two-port 10BASE-T1L with PoDL, powered from the bus, 5 V for the Pi,
a 24 V payload port, and the Sofar mote's power path unchanged except the payload load switch (D17) (~20 W absolute
max, 890 mA per port inductor at 24 V; 50 W in a later revision). Potted.

Claude Code does the schematic capture, up to a design-review package. Nick
reviews, lays out, routes and brings up the board.

## Folders

```
Nereus_Pi_Shield_Adin2111/   live KiCad 10 project, the board ordered at JLC — open Nereus_Pi_Shield_Adin2111.kicad_pro
docs/                        spec, tracker, design log, power-path study
docs/JLC_ORDER_2026-12-04.md first build at JLC: PCB/PCBA settings, stackup, inventory parts, rotations
docs/design-review/          ERC, netlist, PDF and the review package
KiCAD_reference_designs/     BM mote 000639-AB, UrchinCam (read-only)
Archive/                     earlier iterations, junction fix (read-only)
pi-shield-checklist.html     shared visual view of docs/TRACKER.md (open in a browser)
```

## Working on it

- Agents: start with `CLAUDE.md`, then `/agent-entry`.
- People: `docs/TRACKER.md` shows where things stand; `docs/SPEC.md` says what
  we're building and why.
- Close KiCad before an agent edits the project.
