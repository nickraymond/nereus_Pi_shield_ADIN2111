#!/usr/bin/env python3
"""Print this Pi's Bristlemouth node ID (0x + 16 hex digits), made the way Sofar's motes make theirs.

Sofar (bm_protocol src/lib/common/device_info.c, getNodeId, 90c9fcd): 64-bit FNV-1a, start value 0, over the
microcontroller's unique ID. Here the Pi is the processor, so the input is the 8 bytes of its serial number. The ADIN2111
can't supply one: its PHY ID is maker + part number, the same on every chip.
The ID stays with the Pi, not with the shield. Usage: --node-id "$(bm/node_id.py)"
"""
import re
import sys

SERIAL = "/proc/device-tree/serial-number"


def fnv_64a(data, h=0):
    for b in data:
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def node_id(serial):
    s = serial.strip("\0 \n").lower()
    if not re.fullmatch(r"[0-9a-f]{16}", s) or int(s, 16) == 0:
        raise ValueError("not a Pi serial number (want 16 hex digits, not all 0): %r" % serial)
    return fnv_64a(bytes.fromhex(s))


if __name__ == "__main__":
    try:
        with open(sys.argv[1] if len(sys.argv) > 1 else SERIAL) as f:
            print("0x%016x" % node_id(f.read()))
    except (OSError, ValueError) as e:
        sys.exit("no node ID: %s" % e)
