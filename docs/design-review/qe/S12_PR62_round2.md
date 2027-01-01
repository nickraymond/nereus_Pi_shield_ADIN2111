# QE report: PR 62, license file, round 2 (text check)

**Verdict: APPROVED** (no open findings)
Reviewed commit: `0314296fdb2bdcd51b1144858be219407a3c0a71`, base main `fa62f7333a9fcf05da5932994ca0bdf9f1a0a22d`. Not legal advice.

| Round 1 | State | Evidence |
|---|---|---|
| 1 MAJOR: Sofar's permission not mentioned | Fixed | README: covers "only what Nick Buemond has the right to license"; permission "is not on record here yet", with Q8 |
| 2 MAJOR: third-party list incomplete | Fixed | The list starts with "including" and names every item in the round 1 table |
| 3 MINOR: credit conditions, commercial use | Fixed | README names commercial sharing, the license link and the notices, and says LICENSE decides |
| 4 MINOR: no license in bm_sbc / bm_core | Fixed | README says so; new Q14 in SOFAR_QUESTIONS and the checklist, marked not sent |
| 5 NIT: archive tags | Fixed | README: main from the commit that added it; the archive tags keep their own terms |

## Checks
- LICENSE is still byte-identical to the SPDX text.
- Since round 1 only README, SOFAR_QUESTIONS, the checklist and the round 1 report copy changed. The tests were not rerun: no code changed since they passed (151 of 151).
- Checklist page loads with 0 errors.

## Still open, for Nick (none blocks the merge)
- Sofar's answer to Q8: who, when, what. Q14 is to be sent.
- Origin of the UrchinCam symbols and footprint.
- Whether the code in `bringup/` and `bm/` should also get a more open license. It can be added later.

**OK to merge at 0314296** under the standing merge rule. Nick asked for this license himself; once published it can't be withdrawn from people who have a copy.
