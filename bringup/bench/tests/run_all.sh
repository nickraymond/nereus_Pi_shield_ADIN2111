#!/bin/sh
# Runs the bench and app tests in parallel groups (default 8): sh bringup/bench/tests/run_all.sh [groups]
# Ends non-zero if a test fails or if fewer tests ran than were found.
here=$(cd "$(dirname "$0")" && pwd) || exit 1
export PYTHONPATH="$here:$here/../../tests"
exec python3 - "${1:-8}" <<'PY'
import re, subprocess, sys, tempfile, time, unittest

def ids(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from ids(t)
        else:
            yield t.id()

names = ("test_run_board", "test_spotter_bus", "test_shieldtest")
found = [(n, list(ids(unittest.defaultTestLoader.loadTestsFromName(n)))) for n in names]
tests = [t for _, ts in found for t in ts]
start, groups = time.monotonic(), []
for i in range(int(sys.argv[1])):
    if tests[i::int(sys.argv[1])]:
        out = tempfile.TemporaryFile("w+")
        groups.append((subprocess.Popen([sys.executable, "-m", "unittest"] + tests[i::int(sys.argv[1])],
                                        stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT), out))
ran, skipped, bad = 0, 0, 0
for p, out in groups:
    code = p.wait()
    out.seek(0)
    text = out.read()
    m = re.findall(r"^Ran (\d+) tests? in", text, re.M)
    ran += int(m[-1]) if m else 0
    skipped += sum(map(int, re.findall(r"^(?:OK|FAILED) \(.*?skipped=(\d+)", text, re.M)))
    if code:
        bad += 1
        print(text)
print(", ".join("%s %d" % (n, len(ts)) for n, ts in found))
print("%s: ran %d of %d tests (%d skipped) in %d groups, %.0f s" % (
    "FAILED" if bad or ran != len(tests) else "OK", ran, len(tests), skipped, len(groups), time.monotonic() - start))
sys.exit(1 if bad or ran != len(tests) or not tests else 0)
PY
