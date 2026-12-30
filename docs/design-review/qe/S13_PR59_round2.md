# QE review: PR 59, round 2

**Verdict: APPROVED WITH NITS** (0 BLOCKER, 0 MAJOR, 0 MINOR, 1 NIT)
Reviewed commit: `5cbee3109ee05ffad5fc6b9761754b82c0172c9a`. Read-only; nothing run on an N6, shield or Spotter.

## Round 1 findings
| # | Result |
|---|---|
| 1 MAJOR | Closed. `check()` reads the ID and SYNC, every 250 ms in `bench.run` and in the neighbour wait, and once more before a result is returned. My own power-loss script from round 1 now ends with "the shield lost power". `wait_link` needs no check: an all-zero MDIO reply never shows "done", so it raises. The README says to hold the bus on first. |
| 2 | Closed. `bench.clean()` is used in all three places. My half-dropped run now gives `inside FAIL`. |
| 3 | Closed. With no answer at 25 MHz the script goes on at 12.5 MHz. |
| 4-6 | Closed in the text. |

## Findings
| # | Severity | Finding | Evidence | Suggested fix |
|---|---|---|---|---|
| A | NIT | Step 1 has no early stop. If power goes during its 1,000 reads, all remaining reads are counted as wrong before the pins go low, and the step may still say "clean up to" a lower speed. The next step then stops with an error, so nothing passes wrongly. | `first_light.py` `chip()` | Leave the loop at the first wrong ID. |

## Checks
- `test_n6.py` 16 of 16 under CPython; `veth_test.py` passes against Sofar's bm_sbc. Checklist page loads. No KiCad file changed. Repo `git status` clean.
- The wiring table and picture are unchanged since round 1, where they were traced to `netlist.ipc`.

## Could not verify
- MicroPython and mpy-cross (the author ran them). Anything on hardware: INT during reset, that SYNC reads back as 1 (if not, the
  check would stop a good run with a false "lost power"; it does no harm), the real SPI clock, and Python's speed.

**OK to merge at 5cbee31** under the standing merge rule. The first run may go ahead with the bus held on.
