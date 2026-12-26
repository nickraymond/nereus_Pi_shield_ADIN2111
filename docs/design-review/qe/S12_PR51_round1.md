# QE review: S12, PR #51 (LED checks, stage 11 link budget, customer guide), round 1

**Verdict: CHANGES REQUESTED** (3 MAJOR, 6 MINOR, 2 NIT)

Reviewed: `1c14780` against main `62f43c1`, 2026-12-26, on Linux. Simulated board only; nothing has run on a Pi or a shield.

`run_all.sh`: 121 of 121, none skipped, 15 s.

## The four questions

| # | Question | Answer |
| --- | --- | --- |
| 1 | Guide against code and limits | All `shieldtest` commands run in the simulation and the stage 0 table matches `probe_points.json`. Problems: findings 3 to 7 |
| 2 | Loop-cable reasoning | Holds. Netlist: VBUS - L1 - J10 pins 3-4 and GND - L1 - J10 pins 1-2; the same through R8 and L2 for J9 pins 3-4 and 1-2 (windings 1-3 and 2-4 in the PoDL sheet). So a crossed loop is a DC short from VBUS to GND. One ADIN2111 on SPI0 serves both ports, and R8 is on J9 only |
| 3 | D8 dark with no Pi | Holds. The enable of U3 has only R43 to GND, J1 pin 16, U2 and TP8 on it, and D8 is fed from U3's output through JP2 and R44 (DESIGN D21, D25) |
| 4 | Stages 7 and 8 unchanged | Yes, apart from the new LED question. I compared main and this PR over 24 simulated runs (7 and 8, setups a and b; normal, `--no-led`, `--fitted`, no peer, no address, no link): same commands, checks, order and status. The answer key changed from `S7a_led_seen` to `S7a_led_blinked`; nothing else uses the old one |

## Findings

| # | Severity | Finding | Evidence | Suggested fix |
| --- | --- | --- | --- | --- |
| 1 | MAJOR | **Stage 11 can record 9.5 Mbit/s for any link.** It saves the rate it asked for, not the rate that arrived. When the link is slower, Linux can make iperf3 wait instead of losing packets, so loss stays 0 and the first step "passes". 9.5 is also above what 10 Mbit/s can carry as UDP payload. The simulation drops the excess, so the tests can't see this. | Real iperf3 3.16 between two network namespaces, offered 9.5 as in stage 11. Link 8.9: loss 0 %, received 8.65. Link 5.0: loss 0 %, received 4.86. Link 1.5: loss 0 %, received 1.46. Stage 11 would write 9.5 in all three | Record the received rate (`end.sum_received.bits_per_second`). Accept a step only if loss is low **and** the received rate is close to the offered one. Add a simulated link that slows the sender without loss |
| 2 | MAJOR | **Stage 11 has no over-current stop.** `ceilings_a` in `limits.json` has no entry for "11", so the watch is off, with two boards on the supply for several minutes. | 2.0 A simulated input: stage 7 aborts above 0.6 A, stage 11 passes | Add `"11": 0.6`, a test, and stage 11 in README's 600 mA rule. Better still, fail when a stage has no ceiling |
| 3 | MAJOR | **The guide leaves out the power rating of the J5 resistor.** 24 V across 1 kohm is 0.58 W. A common 1/4 W part gets very hot or burns. The code comment says 1 W. | Guide, "What you need" and test 5; `s5_payload.py` | "1 kohm, 1 W" in both places |
| 4 | MINOR | The guide doesn't say how to set up the reference Pi. Without the overlay, driver and iperf3 on it, tests 7, 8 and 11 can't work. | README, host step 5 has it | "Set up its Pi the same way, hostname `nsref`", and `ssh pi@nsref true` as the check |
| 5 | MINOR | "Power goes in at J9 only" contradicts test 6 `b`, where the Spotter feeds J10. | Guide, safety rules and test 6 | "Bench supply at J9 only"; name the test 6 exception |
| 6 | MINOR | Three statements don't match the code. Test 2 "the chip draws its normal current" is only recorded, with no limit. Test 2 tolerances are 1 % + 0.05 V and 10 % + 10 mA. The LED check is in test 7 only, but is listed for 7 and 8. | `limits.json`; `s7_ethernet.py` (`prefix == "S7"`) | Correct the text |
| 7 | MINOR | Stage 11 passes with no TCP result and all pings lost, as long as one UDP rate works. The guide says it fails only on UDP, but an empty row isn't a result. | Simulated: TCP error and 100 % ping loss gives PASS, with empty TCP cells | Fail if a TCP or ping value is missing |
| 8 | MINOR | UDP is measured in one direction only, from the board under test to the reference board. The guide, CSV and table don't say so. | `s11_linkbudget.py`: no `-R` for UDP | Say so, or measure both |
| 9 | MINOR | README's `--fitted` section lists only the two stage 3 checks as not tested; D8 is now a third. | README, "Unattended runs" | Add `S1_d8_lit` |
| 10 | NIT | The new DEV_LOG entry sits below the 2026-12-23 entries; the log is newest first. | `docs/DEV_LOG.md` | Move it up |
| 11 | NIT | The guide lists `FAIL`, `ERROR`, `NEEDS_INPUT`, but not `ABORT` (too much current), the one where a customer should switch off and look. | Guide, first section | Add it |

## Could not verify

- How the ADIN driver and the queue settings on Raspberry Pi OS behave at full rate. Finding 1 was shown with a rate-limited virtual link. Recording the received rate is right either way.
- The definition-of-done doc, any real LED, and the setup scripts on a Pi.

No KiCad file is touched, `probe.html` matches a fresh build, the checklist page loads and the repo is untouched.
