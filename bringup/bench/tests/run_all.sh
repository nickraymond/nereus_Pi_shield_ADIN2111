#!/bin/sh
# Runs the bench and app tests in parallel groups (default 8): sh bringup/bench/tests/run_all.sh [groups]
# Ends non-zero if a test fails, if fewer tests ran than were found, if a file has no tests, or if the groups together
# take longer than RUN_ALL_LIMIT_S (300 s).
here=$(cd "$(dirname "$0")" && pwd) || exit 1
cd "$here" || exit 1  # Python looks in the current folder first: without this, another checkout's tests could run
export PYTHONPATH="$here:$here/../../tests"
exec python3 - "${1:-8}" <<'PY'
import os, re, signal, subprocess, sys, tempfile, time, unittest

def ids(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from ids(t)
        else:
            yield t.id()

names = ("test_run_board", "test_spotter_bus", "test_shieldtest", "test_node_id", "test_console_file", "test_bm_bench")
found = [(n, list(ids(unittest.defaultTestLoader.loadTestsFromName(n)))) for n in names]
tests = [t for _, ts in found for t in ts]
empty = [n for n, ts in found if not ts]
limit = float(os.environ.get("RUN_ALL_LIMIT_S", 300))

def kill(p):
    """The group and everything its tests started."""
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):  # macOS answers "not permitted" for a group that has just ended
        p.kill()
    p.wait()

for s in (signal.SIGTERM, signal.SIGHUP):  # the groups have sessions of their own: end them too
    signal.signal(s, lambda n, _: sys.exit(128 + n))
start, groups = time.monotonic(), []
ran, skipped, bad = 0, 0, 0
try:
    for i in range(int(sys.argv[1])):
        if tests[i::int(sys.argv[1])]:
            out = tempfile.TemporaryFile("w+")
            groups.append((subprocess.Popen([sys.executable, "-m", "unittest", "-v"] + tests[i::int(sys.argv[1])],
                                            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                            start_new_session=True), out))
    for p, out in groups:
        late = ""
        try:
            code = p.wait(max(0, start + limit - time.monotonic()))
        except subprocess.TimeoutExpired:
            kill(p)
            code, late = 1, "STOPPED: this group was still running after %g s; its last test above did not end" % limit
        out.seek(0)
        text = out.read()
        m = re.findall(r"^Ran (\d+) tests? in", text, re.M)
        ran += int(m[-1]) if m else 0
        skipped += sum(map(int, re.findall(r"^(?:OK|FAILED) \(.*?skipped=(\d+)", text, re.M)))
        if code:
            bad += 1
            print(text + "\n" + late)
finally:
    for p, _ in groups:
        if p.poll() is None:
            kill(p)
print(", ".join("%s %d" % (n, len(ts)) for n, ts in found))
for n in empty:
    print("no tests found in %s.py" % n)
ok = not bad and not empty and ran == len(tests)
print("%s: ran %d of %d tests (%d skipped) in %d groups, %.0f s" % (
    "OK" if ok else "FAILED", ran, len(tests), skipped, len(groups), time.monotonic() - start))
sys.exit(0 if ok else 1)
PY
