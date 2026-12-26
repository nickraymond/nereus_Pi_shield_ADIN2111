# QE review: S12, PR #51 (LED checks, stage 11 link budget, customer guide), round 2

**Verdict: APPROVED WITH NITS** (4 NIT, all text; the PR can merge)

Reviewed: `1c14780..b72be65` against main `62f43c1`, 2026-12-26, on Linux. Simulated board only; nothing has run on a Pi or a shield.

`run_all.sh`: 124 of 124, none skipped, 15 s.

## Round 1 findings

| # | Status | What I saw |
| --- | --- | --- |
| 1 MAJOR, UDP rate | Fixed | The stage's own accept rule and JSON reading, on real iperf3 3.16 over a rate-limited virtual link (4 s steps). Link 5.0: every step above 5.0 rejected at 0 % loss, then 4.86 recorded for 5.0 offered. Link 9.4: 9.14 recorded. iperf3 3.12 and 3.18 also report `sum_received` for UDP (source read) |
| 2 MAJOR, over-current stop | Fixed | 2.0 A simulated: stages 7 and 11 both abort above 0.6 A. With "11" removed, both new tests fail |
| 3 MAJOR, J5 resistor | Fixed | "1 kohm, 1 W" in the parts table and in test 5 |
| 4, 5, 6 MINOR, guide | Fixed | Reference Pi set-up, J9 exception, test 2 and test 7 wording match the code and limits |
| 7 MINOR, empty row passes | Fixed | TCP error and 100 % ping loss: FAIL, naming the three missing values |
| 8 MINOR, UDP one way | Fixed | Said in the guide, README, column names and report heading |
| 9 MINOR, 10 NIT, 11 NIT | Fixed | README `--fitted`, DEV_LOG order, `ABORT` |

Stages 7 and 8 give the same output as in round 1 over the 24 simulated runs. Stages 0 to 5 pass, attended and with `--fitted`.

## Findings

| # | Severity | Finding | Suggested fix |
| --- | --- | --- | --- |
| 1 | NIT | The PR text still says 121 / 121 and describes the UDP step by loss only | Update it: 124, received rate, 95 % rule |
| 2 | NIT | In `s11_linkbudget.py`, the new paragraph splits a sentence of the docstring: "and appends one row ..." now stands alone | "Each run appends one row ..." |
| 3 | NIT | README says stages 7-8 turn kernel IPv6 back on; stage 11 does too, so `bm/adin_ifaces.sh` must be rerun after it as well | "stages 7, 8 and 11" |
| 4 | NIT | The guide says `ABORT` means too much current. Stopping a run with Ctrl-C also gives `ABORT` | "or you stopped the run" |

Fixing these needs no new review if only text changes.

## Good to know

Below 8 Mbit/s the steps are 1 Mbit/s apart, so the recorded UDP rate can be almost 1 below the true one. The received rate of each rejected step is in the run's `events.jsonl`.

## Could not verify

Speed through the real ADIN driver and Raspberry Pi OS, real LEDs, the set-up scripts on a Pi, and the definition-of-done doc.

No KiCad file is touched, the checklist page loads and the repo is untouched.
