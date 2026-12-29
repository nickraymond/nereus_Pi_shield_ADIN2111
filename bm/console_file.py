#!/usr/bin/env python3
"""Put a file back together from a Spotter's console log (bm_sbc_sd_stream with SD_CONSOLE=1).

Usage: console_file.py OUT ID LOG [LOG ...]      ID = pieces:bytes:crc32, printed as id=... in the app's "SD start" line
Every piece names its file (the whole file's CRC-32), its number and its own CRC-32, so other transfers in the same log are
left out. OUT is written, and the exit code is 0, only when every piece is there and size and CRC-32 of the whole file
match. Otherwise the missing numbers are printed for SD_LIST (send them with the same SD_CHUNK).
"""
import base64
import re
import sys
import zlib

PIECE = re.compile(rb"@V([0-9a-f]{8})([0-9a-f]{6})([A-Za-z0-9+/=]+)\*([0-9a-f]{8})@")


def collect(data, file_crc):
    """-> ({number: bytes} of that file, damaged)"""
    # A long print may be wrapped by the console or the logger; base64 has no line breaks, so drop them
    got, bad = {}, 0
    for f, n, b64, crc in PIECE.findall(data.replace(b"\r", b"").replace(b"\n", b"")):
        if int(f, 16) != file_crc:
            continue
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


def rebuild(data, pieces, size, file_crc):
    """-> (file or None, message)"""
    got, bad = collect(data, file_crc)
    missing = [i for i in range(pieces) if i not in got]
    text = "pieces %d of %d, damaged %d" % (pieces - len(missing), pieces, bad)
    if missing:
        return None, "%s\nmissing: %s" % (text, ",".join(map(str, missing)))
    out = b"".join(got[i] for i in range(pieces))
    if len(out) != size or zlib.crc32(out) != file_crc:
        return None, "%s\nNOT the file that was sent: %d bytes, CRC-32 %08x; want %d, %08x (sent with two SD_CHUNK sizes? give only the wanted transfer's part of the log)" % (
            text, len(out), zlib.crc32(out), size, file_crc)
    return out, "%s, size and CRC-32 match" % text


def main(argv):
    m = re.fullmatch(r"(\d+):(\d+):([0-9a-f]{8})", argv[2]) if len(argv) > 3 else None
    if not m:
        sys.exit(__doc__)
    data = b""
    for p in argv[3:]:
        with open(p, "rb") as f:
            data += f.read()
    out, message = rebuild(data, int(m[1]), int(m[2]), int(m[3], 16))
    print(message)
    if out is None:
        return 1
    with open(argv[1], "wb") as f:
        f.write(out)
    print("wrote %s" % argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
