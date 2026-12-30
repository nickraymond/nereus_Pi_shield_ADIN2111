# Bristlemouth against a Spotter: board 0037, first real link (2026-12-29)

Shield 0037 (T2 off) on nereus004, BM1 (J10) to SPOT-33507C, powered by the Spotter's bus, bench supply unplugged from
J9 (both connectors share VBUS: never connect both supplies). Nick at the bench. Software: `bm/`, node ID from `bm/node_id.py`.
Raw logs: `~/NereusData/nereus_Pi_shield_ADIN2111/` on nereus004 and Nick's Mac.

## Link

Up in 1.04 s, 10 Mbit/s full duplex, SQI 7 / 7, 0 port errors, D9 green and blinking (Nick). Each end lists the other:
`NEIGHBOR_UP node=c3c564b91856226c port=1` on the Pi, our node on the Spotter's console. So kernel port p0 is the BM1
connector, and Sofar's bridge firmware (v0.13.11) works with bm_sbc over the kernel netdevs.
Supply: 23.8 V at the board, 32-39 mA idle, 39-85 mA while testing, 103 mA peak at boot (Spotter's readings).

## Speed on the bus, by cable (`bm/bench.py`, 95f0af0, 12 messages in flight, two runs each)

Data in one direction; the same amount flows back at the same time (the Spotter's bridge echoes it).

| | 200 mm jumpers | 20 m, spooled in a circular coil |
|---|---|---|
| Link up, median (s) | 1.04 / 1.04 | 1.04 / 1.05 |
| SQI (0-7); mean square error, raw | 7; 32 | 7; 32 |
| Voltage at the board (V) | 23.84 / 23.84 | 23.82 / 23.82 |
| Echo 64 bytes (Mbit/s) | 2.006 / 1.994 | 2.018 / 2.007 |
| Echo 512 bytes | 6.969 / 6.960 | 6.925 / 6.785 |
| Echo 1024 bytes | 8.876 / 8.544 | 8.580 / 8.767 |
| Echo 1400 bytes | 9.210 / 9.209 | 9.174 / 9.215 |
| 1400 bytes for 1 min | 9.215 / 9.158 | 9.248 / 9.187 |
| Lost in that minute (%) | 0.069 / 0.100 | 0.032 / 0.075 |
| 12 MB file and back, median (s) | 10.46 / 10.45 | 10.43 / 10.43 |
| Files identical | 6 of 6 | 6 of 6 |
| Pieces resent, 3 files | 13 / 16 | 10 / 24 |

No difference between the cables beyond run-to-run scatter (up to 2 %, once 4 %). SQI was at its maximum on both, so this does
not show how long a cable can be. The line caps 1400-byte messages at about 9.3 Mbit/s.
Ten minutes at 8 in flight: 8.55 Mbit/s, 204 of 458,128 unanswered (0.045 %), lost or damaged on the way (a damaged
message is dropped before the app sees it); the port counted 0 errors. Where they get lost: next section.
`file_echo` used 16-18 % of one core on the Pi, `echo_speed` at most 48 %.
Packets are limited to 1500 bytes, so larger data is always split.

## Lost messages: the ADIN2111's receive buffer (`bm/loss.py`, 20 m cable, 60 s per run)

At 12 in flight the PHY received 48,420 frames and Linux got 48,338: 82 missing, and the chip's own counter
`rx_dropped_fifo_full` said 82. CRC, alignment and PHY errors: 0. At reset the chip gives each of its 7 queues 4 kB (`FIFO_SIZE`
0x2222222), less than 3 messages of 1400 bytes; the losses come when Linux doesn't fetch them in time. Two of the 7 queues
(high priority) are never read by the Linux driver, so `bringup/pi/build_adin1110_fifo.sh` gives their memory to the normal
receive queues: 8 kB per port (0x2204042), one added driver option, installed beside the kernel's own driver.

| In flight | Kernel's driver, 4 kB: Mbit/s | Lost | 8 kB: Mbit/s | Lost |
|---|---|---|---|---|
| 2 | 3.72 | 0 of 19,920 | - | - |
| 4 | 6.82 | 18 (0.049 %) | 7.09 | 0 of 38,006 |
| 5 | 7.36 | 30 (0.076 %) | 7.55 | 0 of 40,468 |
| 6 | 7.72 | 50 (0.121 %) | 7.91 | 0 of 42,376 |
| 8 | 8.25 | 42 (0.095 %) | 8.20 | 6 (0.014 %) |
| 12 | 9.01-9.08 | 61, 72 (0.125, 0.149 %) | 9.14, 9.05 | 19, 21 (0.039, 0.043 %) |

One 60 s run per cell value. Buffer-full drops at 12 in flight: 57 of the 72 lost with 4 kB, 3 of the 21 with 8 kB, and 5 over all five loads
of the first 8 kB series (25 lost). So the buffer caused most of the losses with 4 kB, and few of those left. `bench.py` with 8 kB, one run: 0.006 %
lost in the minute, 0 pieces resent in three 12 MB files, 9.15 Mbit/s: fewer losses, not more speed. Of the 21 still lost in the last
run, 12 never reached the kernel's port on the way out, 3 were buffer drops and 6 are unexplained.
The losses tend to come every 0.53 s, cause not known; switching the unused port off (one PHY poll less) did not change it.

## Power, shield and Pi Zero 2 W together (Spotter's bus readings, every 10 s, 9-10 per state)

| State | Mean | Highest | Power |
|---|---|---|---|
| Idle, link up | 37.6 mA | 41.0 mA | 0.90 W |
| Full speed, 9.17 Mbit/s | 51.0 mA | 68.8 mA | 1.22 W |
| Both ports down | 35.8 mA | 49.5 mA | 0.86 W |
| ADIN2111 off (reset and SPI lines low first) | 32.6 mA | 33.0 mA | 0.78 W |

23.89 V, Pi at 39-42 C, no throttling. Peaks shorter than the readings are not seen. Link and neighbour came back after the ADIN2111 was off.

## A 12 MB video (H.264, 1080p, 11,987,687 bytes), three routes

| Route | Time | Rate | Result |
|---|---|---|---|
| Bus to the Spotter's bridge and back (`file_echo`), jumpers | 10.4-11.7 s, 4 runs | 8.2-9.2 Mbit/s | identical, 0-4 of 8,563 pieces resent |
| Spotter's SD card (`sd_stream`), jumpers | 190 s | 63 kB/s | 24,700 bytes (19 pieces) missing |
| Topside Pi (nereus000) through the Spotter's USB console (`sd_stream` with `SD_CONSOLE=1`, `console_file.py`), 20 m cable | 444 s | 27 kB/s | identical, 12,488 of 12,488 pieces in one pass |

The two routes through the Spotter pass the bridge's 1 Mbaud UART to the main board, and nothing on them acknowledges a message
(bm_protocol `ncp_uart.cpp`: 16-message queue).

SD card, size on the card against bytes sent (contents not checked): complete at 10 (130 kB), 20, 40, 60, 70 kB/s (1 MB each)
and 63 kB/s (12 MB pattern); one piece lost at 80 kB/s (1 MB). The video lost 19 pieces at the same 63 kB/s, so one clean run does
not prove a rate. The Spotter's SD write-error count went from 0 to 9 over these runs, cause unknown, not in step with the losses; it
later reached 12 with nothing of ours being written.
USB console, 500 kB files: all 521 pieces at 20 kB/s, 457 of 521 at 40 kB/s (losses start at piece 203, like a queue filling up).

Recheck after the review's changes to the tools (d3b89d4, 20 m cable, before 12:28 PM Pacific): 9.04 Mbit/s at 1400 bytes,
9.12 Mbit/s and 0.080 % unanswered over a minute, 12 MB file and back 10.59 s (3 of 3 identical), 0 port errors: 1-4 % slower than the
earlier 20 m runs on most speeds, one run, similar to the spread between runs. USB console, 500 kB at 20 kB/s: 521 of 521 pieces, size
and CRC-32 match; with one piece taken out of the log it was named and no file was written.

shieldtest stage 6b (20 m cable, 12:06 PM Pacific): PASS, SQI 7, 31 Bristlemouth frames, 0 receive errors, 23.82 V.

## Vetting on Spotter power without hands, night of 2026-12-29

20 power cycles (bus on 2 minutes, every 5 minutes, 3:50 to 5:27 PM Pacific), 20 of 20 good:

| | Lowest | Median | Highest |
|---|---|---|---|
| BM1 link up, after the kernel starts | 21.4 s | 21.5 s | 21.6 s |
| nereus004 answers, after the bus comes on | 33.9 s | 34.4 s | 35.3 s |
| Pi off before the bus goes off | 65.6 s | 67.3 s | 76.7 s |
| Speed in the 3 s check | 8.35 Mbit/s | 8.83 Mbit/s | 9.26 Mbit/s |

Soak, 1400-byte messages at full speed with the 8 kB driver, 20 m coil, 115 measured minutes a run:

| Run | Median | Unanswered | Pi, highest |
|---|---|---|---|
| 1 | 9.22 Mbit/s | 0.045 % | 43.5 C |
| 2 | 9.22 Mbit/s | 0.042 % | 43.5 C |
| 3 | 9.21 Mbit/s | 0.046 % | 44.0 C |
| 4 | 9.22 Mbit/s | 0.042 % | 44.0 C |

Together 9,952 of 22,723,233 messages unanswered (0.044 %), 0 corrupted, 0 link downs, 0 port errors, SQI 7, 23.74-23.80 V, Spotter battery
4.07-4.08 V. An earlier run stopped after 73 good minutes: the bench program gave up on a register read that the kernel's 1 Hz poll had
spoiled (0.71 % of reads under full traffic; two wrong in a row in each of the 10 failures looked at); it now takes the middle of five.

The new `build_adin1110_fifo.sh` ran once on nereus004; after a reboot `fifo_size` = 35668034 and dmesg says `FIFO_SIZE 0x2204042`.

The customer guide was followed from a fresh clone of main: Pi set-up, simulated run, tests 1-5 without hands, test 6 on J10, LEDs and report
work. Not tried: installing on a freshly flashed card (this Pi was set up already), everything that needs hands, and test 12 (needs the cable off;
passed before). Four gaps in the text are corrected.

Raw data: `~/NereusData/nereus_Pi_shield_ADIN2111/bringup/0037/spotter-vetting-2026-12-29/` on the Mac.

## Open

- A longer cable, to find the limit. BM2, once T2 is back.
- What delays Linux about every half second, and the few messages lost on the way out at full speed.
- A file on the Spotter's SD card needs numbered pieces and a check of what arrived; the console route has both.
- Full bus speed to a topside computer needs its own port on the bus (a second shield): not tried.
