#!/usr/bin/env python3
"""Put mac=<MAC> on the active adin2111-shield overlay line of a config.txt; every other parameter stays.

Usage: config_mac.py <config.txt> <12 hex digits> [--yes]     (called by setup_host.sh)
Shows the old and the new line and asks, unless --yes. Keeps the first backup (<config.txt>.before-mac).
Exit: 0 the line is right (changed or already so), 1 declined or failed, 3 no active overlay line.
"""

import os
import re
import shutil
import sys

LINE = re.compile(r"^\s*dtoverlay=adin2111-shield(?=[,\s]|$)")


def with_mac(line, mac):
    params = line.strip().split(",")
    old = [i for i, p in enumerate(params) if p.strip().startswith("mac=")]
    if old:
        params[old[0]] = "mac=" + mac
        params = [p for i, p in enumerate(params) if i not in old[1:]]
    else:
        params.append("mac=" + mac)
    return ",".join(params)


def main(argv):
    path, mac, yes = argv[0], argv[1], "--yes" in argv[2:]
    with open(path) as f:
        lines = f.read().split("\n")
    active = [i for i, l in enumerate(lines) if LINE.match(l)]
    if not active:
        return 3
    for i in active:
        if re.search(r"[\s#]", lines[i].strip()):
            print("%s line %d has a space or a # in it: %r. Put the note on its own line, then run this again"
                  % (path, i + 1, lines[i]))
            return 1
    change = [i for i in active if with_mac(lines[i], mac) != lines[i].strip()]
    if not change:
        print("already has the shield lines with this MAC address; leaving it alone")
        return 0
    print("%s needs the ADIN's MAC address:" % path)
    for i in change:
        print("    old: %s\n    new: %s" % (lines[i], with_mac(lines[i], mac)))
        lines[i] = with_mac(lines[i], mac)
    if not yes:
        sys.stdout.write("change it? [y/N] ")
        sys.stdout.flush()
        if sys.stdin.readline().strip() != "y":
            print("not changed")
            return 1
    backup = path + ".before-mac"
    if not os.path.exists(backup):
        shutil.copy2(path, backup)
    tmp = path + ".new"
    with open(tmp, "w") as f:
        f.write("\n".join(lines))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    with open(path) as f:
        if any(with_mac(l, mac) != l.strip() for l in f.read().split("\n") if LINE.match(l)):
            print("%s is not as written; restore it from %s" % (path, backup))
            return 1
    print("changed; the original is at %s" % backup)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
