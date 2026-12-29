#!/usr/bin/env python3
"""Put a file back together from a Spotter's console log (bm_sbc_sd_stream with SD_CONSOLE=1).

Usage: console_file.py OUT PIECES LOG [LOG ...]    PIECES = "chunks" in the app's "SD done" line
Each piece carries its number and a CRC-32. Exit 0 and OUT written only when every piece is there; otherwise the missing
numbers are printed for SD_LIST.
"""
import base64
import re
import sys
import zlib

PIECE = re.compile(rb"@V([0-9a-f]{6})([A-Za-z0-9+/=]+)\*([0-9a-f]{8})@")


def collect(data):
    """-> ({number: bytes}, damaged)"""
    # A long print may be wrapped by the console or the logger; base64 has no line breaks, so drop them
    got, bad = {}, 0
    for n, b64, crc in PIECE.findall(data.replace(b"\r", b"").replace(b"\n", b"")):
        try:
            d = base64.b64decode(b64, validate=True)
        except ValueError:
            bad += 1
            continue
        if zlib.crc32(d) == int(crc, 16):
            got[int(n, 16)] = d
        else:
            bad += 1
    return got, bad


def main(argv):
    if len(argv) < 4:
        sys.exit(__doc__)
    data = b""
    for p in argv[3:]:
        with open(p, "rb") as f:
            data += f.read()
    got, bad = collect(data)
    want = int(argv[2])
    missing = [i for i in range(want) if i not in got]
    print("pieces %d of %d, damaged %d" % (want - len(missing), want, bad))
    if missing:
        print("missing: %s" % ",".join(map(str, missing)))
        return 1
    with open(argv[1], "wb") as f:
        for i in range(want):
            f.write(got[i])
    print("wrote %s" % argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
