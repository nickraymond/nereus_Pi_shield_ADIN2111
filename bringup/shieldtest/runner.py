"""Sequential, gated stage runner.

A run = one board, a range of stages. Each stage records measurements against limits; the run stops at
the first stage that is not PASS (unless --continue). Everything goes to the run folder as it happens,
so a crash or abort keeps what was measured.

Bench input (a meter reading, "fit the J8 plug") never blocks an agent: the runner writes the request
to <board>/pending.json, prints a WAITING line, and polls <board>/manual.json until a fresh answer is
recorded with `shieldtest record` (or, on a terminal, reads it from stdin).
"""

import csv
import datetime as dt
import json
import math
import os
import re
import signal
import sys
import time
import traceback

from . import pins

PASS, FAIL, NEEDS_INPUT, SKIP, ERROR, ABORT = "PASS", "FAIL", "NEEDS_INPUT", "SKIP", "ERROR", "ABORT"
INA_CURRENT = re.compile(r"S\d+_\w+_(ma|w)")  # every metric worked out from the INA232's current
NOT_TESTED = "not tested"  # recorded for a check a run left out on purpose; never counts as a pass
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")


def _home():
    """The invoking user's home, also under sudo (the runner runs as root; `record` runs as the user)."""
    user = os.environ.get("SUDO_USER")
    if user and hasattr(os, "geteuid") and os.geteuid() == 0:
        import pwd
        return pwd.getpwnam(user).pw_dir
    return os.path.expanduser("~")


def default_data_root():
    return os.environ.get("SHIELDTEST_DATA", os.path.join(_home(), "NereusData/nereus_Pi_shield_ADIN2111/bringup"))


def own_chain(path):
    """chown `path` and each parent up to (not including) the user's home: makedirs under sudo made them root's."""
    home = os.path.abspath(_home())
    p = os.path.abspath(path)
    chain = []
    while p.startswith(home + os.sep):
        chain.append(p)
        p = os.path.dirname(p)
    for c in chain:
        own_one(c)


def own_one(path):
    uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
    if uid and gid and hasattr(os, "geteuid") and os.geteuid() == 0:
        try:
            os.chown(path, int(uid), int(gid))
        except OSError:
            pass


def own(*paths):
    """Under sudo, give files back to the invoking user so `shieldtest record` (not root) can write them."""
    uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
    if not (uid and gid and hasattr(os, "geteuid") and os.geteuid() == 0):
        return
    for p in paths:
        for root, dirs, files in os.walk(p) if os.path.isdir(p) else [(os.path.dirname(p), [], [os.path.basename(p)])]:
            for n in [root] + [os.path.join(root, f) for f in files + dirs]:
                try:
                    os.chown(n, int(uid), int(gid))
                except OSError:
                    pass


def load_json(name):
    with open(os.path.join(DATA_DIR, name)) as f:
        return json.load(f)


def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


class Abort(Exception):
    pass


class NeedsInput(Exception):
    pass


class StageSkip(Exception):
    pass


# ---------------------------------------------------------------------------------------------
class ManualStore:
    """Values typed at the bench: <board>/manual.json {key: {"value", "at", "t"[, "sim"]}}.

    A store opened for a simulated run tags what it writes "sim": true; a store for a real run never returns
    tagged values, so dry-run readings cannot stand in for real ones (QE S12 #2).
    """

    def __init__(self, board_dir, sim=False):
        self.sim = bool(sim)
        self.path = os.path.join(board_dir, "manual.json")
        self.pending_path = os.path.join(board_dir, "pending.json")
        os.makedirs(board_dir, exist_ok=True)
        own(board_dir)

    def load(self):
        if not os.path.exists(self.path):
            return {}
        with open(self.path) as f:
            return json.load(f)

    def put(self, key, value, source=None):
        """source: where a value came from when nobody typed it, e.g. "spotter console" (kept in manual.json)."""
        d = self.load()
        if self.sim and key in d and not d[key].get("sim"):
            raise RuntimeError("%s already holds a real reading for %s; a simulated run will not overwrite it "
                               "(use another --data for dry runs)" % (self.path, key))
        d[key] = {"value": value, "at": now_iso(), "t": time.time()}
        if source:
            d[key]["source"] = source
        if self.sim:
            d[key]["sim"] = True
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)
        own(self.path)
        if os.path.exists(self.pending_path):
            try:
                with open(self.pending_path) as f:
                    pend = json.load(f)
                if pend.get("key") == key:
                    os.remove(self.pending_path)
            except (OSError, ValueError):
                pass

    def source(self, key):
        e = self.load().get(key) or {}
        return e.get("source", "typed")

    def get(self, key, newer_than=None):
        e = self.load().get(key)
        if e is None or (newer_than is not None and e.get("t", 0) < newer_than):
            return None
        if e.get("sim") and not self.sim:
            return None  # a simulated reading never counts in a real run
        return e["value"]

    def set_pending(self, key, prompt, kind):
        with open(self.pending_path, "w") as f:
            json.dump({"key": key, "prompt": prompt, "kind": kind, "at": now_iso()}, f, indent=1)
        own(self.pending_path)

    def pending(self):
        if not os.path.exists(self.pending_path):
            return None
        with open(self.pending_path) as f:
            return json.load(f)


class RunLog:
    def __init__(self, run_dir):
        self.dir = run_dir
        os.makedirs(run_dir, exist_ok=True)
        self._ev = open(os.path.join(run_dir, "events.jsonl"), "a")
        new_m = not os.path.exists(os.path.join(run_dir, "measurements.csv"))
        self._m = open(os.path.join(run_dir, "measurements.csv"), "a", newline="")
        self._mw = csv.writer(self._m)
        if new_m:
            self._mw.writerow(["time", "stage", "key", "value", "unit", "min", "max", "ok", "source", "note"])
        new_p = not os.path.exists(os.path.join(run_dir, "power.csv"))
        self._p = open(os.path.join(run_dir, "power.csv"), "a", newline="")
        self._pw = csv.writer(self._p)
        if new_p:
            self._pw.writerow(["t_s", "stage", "vbus_v", "current_a"])

    def event(self, **kw):
        kw.setdefault("time", now_iso())
        self._ev.write(json.dumps(kw, default=str) + "\n")
        self._ev.flush()

    def measurement(self, stage, key, value, unit, lo, hi, ok, source, note=""):
        self._mw.writerow([now_iso(), stage, key, value, unit, lo, hi, ok, source, note])
        self._m.flush()

    def power(self, t, stage, v, a):
        self._pw.writerow(["%.2f" % t, stage, "%.3f" % v, "%.5f" % a])
        self._p.flush()

    def artifact(self, name, text):
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(text)

    def close(self):
        for f in (self._ev, self._m, self._p):
            f.close()


# ---------------------------------------------------------------------------------------------
class Ctx:
    """What a stage sees: hardware, limits, bench input, logging, a watched sleep."""

    def __init__(self, board, board_dir, log, hw, opts, answer_fn=None, out=print):
        self.board = board
        self.board_dir = board_dir
        self.log = log
        self.hw = hw
        self.opts = opts
        self.limits = load_json("limits.json")
        self.manual = ManualStore(board_dir, sim=opts.get("sim"))
        self.answer_fn = answer_fn
        self.out = out
        self.stage = None
        self.items = []
        self.untested = []
        self.metrics = {}
        self.ceiling_a = None
        self.power_ok = False
        self._over = 0
        self.t0 = hw.clock.monotonic()

    # --- time and the power watch --------------------------------------------------------
    def now(self):
        return self.hw.clock.monotonic()

    def sleep(self, s):
        end = self.now() + s
        while True:
            left = end - self.now()
            if left <= 0:
                break
            self.hw.clock.sleep(min(0.1, left))
            self.poll_power()

    def poll_power(self):
        if not self.power_ok:
            return None
        try:
            v, a = self.hw.ina.bus_v(), self.hw.ina.current_a()
        except OSError as e:
            self.log.event(stage=self.stage, event="power_read_error", error=str(e))
            return None
        self.log.power(self.now() - self.t0, self.stage, v, a)
        if self.ceiling_a is not None and a > self.ceiling_a:
            self._over += 1
            if self._over >= 2:
                self.safe_state()
                raise Abort("input current %.3f A above this stage's ceiling %.3f A (INA232)"
                            % (a, self.ceiling_a))
        else:
            self._over = 0
        return v, a

    def run_watched(self, cmd, timeout=120):
        """Run a shell command while sampling the INA232 (so the stage ceiling still holds during a long
        ping / iperf3 / tcpdump, QE S12 #8). Returns (rc, output); rc 124 on timeout. An abort kills it."""
        job = self.hw.sh.start(cmd)
        end = self.now() + timeout
        try:
            while job.poll() is None:
                if self.now() > end:
                    job.kill()
                    return 124, job.output() + "\n[timed out after %d s]" % timeout
                self.sleep(0.1)
        except BaseException:
            job.kill()
            raise
        return job.poll(), job.output()

    def avg_power(self, seconds=1.0):
        """Mean (vbus V, current A) over `seconds` from the INA232, ~10 Hz."""
        vs, cs = [], []
        end = self.now() + seconds
        while self.now() < end:
            r = self.poll_power() if self.power_ok else (self.hw.ina.bus_v(), self.hw.ina.current_a())
            if r:
                vs.append(r[0])
                cs.append(r[1])
            self.hw.clock.sleep(0.1)
        if not cs:
            raise Abort("no INA232 readings")
        return sum(vs) / len(vs), sum(cs) / len(cs)

    def safe_state(self):
        hw = self.hw
        for fn in (lambda: hw.gpio.output(pins.PAYLOAD_EN, 0),
                   lambda: hw.gpio.output(pins.MOTOR_NSLEEP, 0),
                   lambda: hw.pwm.off(pins.PWM_CHANNEL_IN1),
                   lambda: hw.pwm.off(pins.PWM_CHANNEL_IN2)):
            try:
                fn()
            except Exception as e:  # keep going: every output gets its chance to go safe
                self.log.event(stage=self.stage, event="safe_state_error", error=str(e))

    # --- limits ----------------------------------------------------------------------------
    def limit(self, key):
        if key in self.limits:
            return self.limits[key]
        alt = limit_base(key)
        return self.limits.get(alt, {"record": True, "source": "no limit defined"})

    def ref_value(self, key):
        v = self.manual.get(key)
        if v is None:
            raise NeedsInput("reference reading %s missing: record it (stage 0)" % key)
        return parse_number(v)

    def measure(self, key, value, unit=None, note="", expect=None):
        """Record `value` under `key` and check it against limits.json (or `expect` (lo, hi))."""
        if self.unseen(key):
            return True
        lim = self.limit(key)
        unit = unit if unit is not None else lim.get("unit", "")
        lo = hi = None
        ok = True
        if expect is not None:
            lo, hi = expect
        elif "eq" in lim:
            want = lim["eq"]
            want_v = int(want, 16) if isinstance(want, str) and want.startswith("0x") else want
            ok = value == want_v
            lo = hi = want
        elif "ref" in lim:
            ref = self.ref_value(lim["ref"])
            note = ("%s; " % note if note else "") + "ref %s = %g (%s)" % (lim["ref"], ref,
                                                                         self.manual.source(lim["ref"]))
            tol = lim.get("tol_abs", 0) + abs(ref) * lim.get("tol_rel", 0)
            lo, hi = ref - tol, ref + tol
        elif not lim.get("record"):
            lo, hi = lim.get("min"), lim.get("max")
        if lo is not None and not isinstance(lo, str) and value is not None and "eq" not in lim:
            ok = ok and value >= lo
        if hi is not None and not isinstance(hi, str) and value is not None and "eq" not in lim:
            ok = ok and value <= hi
        if value is None:
            ok = False
        shown = ("0x%08X" % value) if isinstance(lim.get("eq"), str) and isinstance(value, int) else value
        self.items.append({"key": key, "value": shown, "unit": unit, "min": lo, "max": hi, "ok": ok})
        self.metrics[key] = shown
        self.log.measurement(self.stage, key, shown, unit, lo, hi, ok, lim.get("source", ""), note)
        self.out("  %-24s %-14s %-6s %s" % (key, _fmt(shown), unit,
                                           ("ok" if ok else "FAIL") + _range(lo, hi)))
        return ok

    def check(self, key, ok, note=""):
        self.items.append({"key": key, "value": bool(ok), "unit": "", "min": None, "max": None, "ok": bool(ok)})
        self.metrics[key] = bool(ok)
        self.log.measurement(self.stage, key, bool(ok), "", "", "", bool(ok), "", note)
        self.out("  %-24s %-14s %s%s" % (key, "yes" if ok else "no", "ok" if ok else "FAIL",
                                       ("  (" + note + ")") if note else ""))
        return ok

    def unseen(self, key):
        """--power-bm1: the supply current doesn't pass the INA232's shunt, so a number (or a pass) would mean nothing."""
        if not (self.opts.get("power_bm1") and INA_CURRENT.fullmatch(key)):
            return False
        self._record(key, NOT_TESTED, note="--power-bm1: this current does not pass the INA232")
        return True

    def record(self, key, value, unit="", note=""):
        if not self.unseen(key):
            self._record(key, value, unit, note)

    def _record(self, key, value, unit="", note=""):
        if value == NOT_TESTED:
            self.untested.append(key)
        self.metrics[key] = value
        self.log.measurement(self.stage, key, value, unit, "", "", "", "record", note)
        self.out("  %-24s %-14s %-6s recorded" % (key, _fmt(value), unit))

    # --- bench input -----------------------------------------------------------------------
    def unattended(self):
        """"--fitted" (loads on the board) or "--bare" (nothing on the board) when nobody is at the bench, else None."""
        return "--fitted" if self.opts.get("fitted") else "--bare" if self.opts.get("bare") else None

    def not_tested(self, why, *keys):
        for k in keys:
            self.record(k, NOT_TESTED, note=why)

    def fitted(self, key, what):
        """A bench fixture: with --fitted (unattended runs) it is on the board already and nobody is asked."""
        if self.opts.get("fitted"):
            self.record(key, "fitted", note="--fitted: %s left on the board" % what)
            return
        if self.opts.get("bare"):
            self.record(key, NOT_TESTED, note="--bare: no %s on the board" % what)
            return
        self.ask(key, "Fit %s" % what, "action")

    def look(self, key, prompt):
        """A yes/no that only a person can answer (an LED). In a --fitted / --bare run it is recorded not tested."""
        if self.unattended():
            self.record(key, NOT_TESTED, note="%s: nobody to look (%s)" % (self.unattended(), prompt))
            return None
        return self.check(key, self.ask(key, prompt, "yesno"), prompt)

    def ask(self, key, prompt, kind="value", timeout=None):
        """Get a fresh answer from the bench. kind: value | action (any answer = done) | yesno."""
        if self.unattended():  # nobody to answer, so don't wait an hour (QE PR #43 #2)
            raise NeedsInput("%s run: %s needs a person (%s)" % (self.unattended(), key, prompt))
        asked = time.time()
        self.manual.set_pending(key, prompt, kind)
        self.log.event(stage=self.stage, event="waiting", key=key, prompt=prompt, kind=kind)
        self.out("WAITING %s: %s" % (key, prompt))
        self.out("        answer (from bringup/): python3 -m shieldtest record --board %s --key %s --value <%s>"
                 % (self.board, key, {"action": "done", "yesno": "yes|no"}.get(kind, "reading")))
        if self.answer_fn is not None:
            ans = self.answer_fn(key, prompt, kind)
            self.manual.put(key, ans)
        elif sys.stdin.isatty() and not self.opts.get("no_tty"):
            ans = input("> ").strip()
            self.manual.put(key, ans)
        else:
            timeout = timeout or self.opts.get("wait_timeout", 3600)
            end = time.time() + timeout
            while True:
                ans = self.manual.get(key, newer_than=asked)
                if ans is not None:
                    break
                if time.time() > end:
                    raise NeedsInput("no answer for %s within %d s" % (key, timeout))
                time.sleep(1.0)
                self.poll_power()
        self.log.event(stage=self.stage, event="answer", key=key, value=ans)
        if kind == "yesno":
            return str(ans).strip().lower() in ("y", "yes", "true", "1", "ok")
        return ans


def parse_number(s):
    """A bench reading, typed in the unit its row shows: '3.31', '12k', '4.7 kohm', 'OL', 'open', '1M'.

    k = 1e3 and M or meg = 1e6 (resistance). A lowercase m and milli prefixes are refused rather than guessed: type '45' in a
    mA row, not '45mA'. OL / open -> inf.
    """
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip().replace("Ω", "").replace("ω", "")
    low = t.lower()
    for word in ("ohms", "ohm"):
        if low.endswith(word):
            t, low = t[: -len(word)].strip(), low[: -len(word)].strip()
    if low in ("ol", "o.l", "o.l.", "open", "inf"):
        return math.inf
    if low.endswith(("mv", "ma", "ms")):
        raise ValueError("reading %r: type it in the row's unit, without a milli prefix" % s)
    if low and low[-1] in "vas%":
        t, low = t[:-1].strip(), low[:-1].strip()
    mult = 1.0
    if low.endswith("meg"):
        t, mult = t[:-3], 1e6
    elif low.endswith("k"):
        t, mult = t[:-1], 1e3
    elif t.endswith("M"):
        t, mult = t[:-1], 1e6
    elif t.endswith("m"):
        raise ValueError("reading %r: 'm' is ambiguous; use M (or meg) for megaohm" % s)
    return float(t.strip()) * mult


def _fmt(v):
    if isinstance(v, float):
        return "%.4g" % v
    return str(v)


def _range(lo, hi):
    if lo is None and hi is None:
        return ""
    if lo == hi:
        return "  (= %s)" % lo
    if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
        return "  [%.4g .. %.4g]" % (lo, hi)
    if isinstance(lo, (int, float)):
        return "  [>= %.4g]" % lo
    if isinstance(hi, (int, float)):
        return "  [<= %.4g]" % hi
    return ""


# ---------------------------------------------------------------------------------------------
def run_board(board, stages, hw, opts, data_root=None, answer_fn=None, out=print):
    """Run `stages` (list of stage modules) in order. Returns (overall status, results dict)."""
    data_root = data_root or default_data_root()
    board_dir = os.path.join(data_root, board)
    stamp = dt.datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    ids = [s.ID for s in stages]
    run_dir = os.path.join(board_dir, "%s_s%s-%s" % (stamp, ids[0], ids[-1]))
    log = RunLog(run_dir)
    own_chain(run_dir)
    ctx = Ctx(board, board_dir, log, hw, opts, answer_fn=answer_fn, out=out)
    ctx.safe_state()  # also undoes outputs left on by an earlier run that was killed

    def _on_signal(signum, _frame):
        raise Abort("stopped by signal %d" % signum)
    old_handlers = {}
    if not opts.get("sim"):
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            try:
                old_handlers[sig] = signal.signal(sig, _on_signal)
            except (ValueError, OSError):  # not the main thread
                pass
    results = {"board": board, "started": now_iso(), "host": opts.get("host", ""), "sim": bool(opts.get("sim")),
               "detailed": bool(opts.get("detailed")), "stages": {}, "metrics": {}}
    log.event(event="run_start", board=board, stages=ids, opts={k: v for k, v in opts.items()})
    overall = PASS
    out("Board %s, stages %s, log %s" % (board, ",".join(ids), run_dir))
    try:
        for st in stages:
            ctx.stage, ctx.items, ctx.untested = st.ID, [], []
            ctx.ceiling_a = ctx.limits["ceilings_a"].get(st.ID)
            out("\n== Stage %s: %s" % (st.ID, st.NAME))
            log.event(stage=st.ID, event="stage_start", name=st.NAME)
            status, note = PASS, ""
            try:
                st.run(ctx)
                if any(not i["ok"] for i in ctx.items):
                    status = FAIL
            except StageSkip as e:
                status, note = SKIP, str(e)
            except NeedsInput as e:
                status, note = NEEDS_INPUT, str(e)
            except Abort as e:
                status, note = ABORT, str(e)
            except Exception as e:  # report with context, keep the data
                status, note = ERROR, "%s: %s" % (type(e).__name__, e)
                log.event(stage=st.ID, event="traceback", text=traceback.format_exc())
            finally:
                ctx.safe_state()
            failed = [i["key"] for i in ctx.items if not i["ok"]]
            if ctx.untested:  # a PASS with checks left out says so (--fitted, QE-style "not tested, not passed")
                note = "; ".join(x for x in (note, "not tested: " + ", ".join(ctx.untested)) if x)
            results["stages"][stage_key(st, opts)] = {"name": st.NAME, "status": status, "note": note,
                                                      "failed": failed, "untested": list(ctx.untested),
                                                      "passed": [i["key"] for i in ctx.items if i["ok"]]}
            log.event(stage=st.ID, event="stage_end", status=status, note=note, failed=failed)
            out("-- Stage %s: %s%s%s" % (stage_key(st, opts), status, ("  " + note) if note else "",
                                         ("  failed: " + ", ".join(failed)) if failed else ""))
            if status not in (PASS, SKIP):
                overall = status if overall == PASS else overall
                # --continue goes on past a FAIL (or a missing reading), never past an ABORT:
                # an over-current or a signal stops the run (QE S12 #3)
                if status == ABORT or not opts.get("continue"):
                    break
    finally:
        results["metrics"] = ctx.metrics
        results["finished"] = now_iso()
        done = [v["status"] for v in results["stages"].values()]
        if overall == PASS and done and all(x == SKIP for x in done):
            overall = SKIP  # nothing ran (QE S12 #13)
        results["status"] = overall
        with open(os.path.join(run_dir, "results.json"), "w") as f:
            json.dump(results, f, indent=1, default=str)
        _merge_latest(board_dir, results)
        log.event(event="run_end", status=overall)
        log.close()
        own(board_dir)
        for sig, h in old_handlers.items():
            signal.signal(sig, h)
    out("\nRun %s: %s  (%s)" % (board, overall, run_dir))
    return overall, results


def stage_key(st, opts):
    """Results key: the stage id, plus the setup letter for stages run once per wiring (6a, 7b, ...), so one
    setup's PASS never hides the other's FAIL and a setup never run stays blank (QE PR #42 #2)."""
    return st.ID + opts.get("setup", "a") if getattr(st, "PER_SETUP", False) else st.ID


def limit_base(key):
    """Setup keys share their stage's limits: S6a_x / S6b_x -> S6_x, S7a_x / S8b_x -> S7_x; else None."""
    m = re.match(r"S([678])[ab]?_(.+)$", key)
    return ("S6_" if m.group(1) == "6" else "S7_") + m.group(2) if m else None


def _merge_latest(board_dir, results):
    """<board>/latest.json: newest status per stage and value per metric across runs (feeds the report)."""
    p = os.path.join(board_dir, "latest.json")
    d = {"board": results["board"], "stages": {}, "metrics": {}}
    if os.path.exists(p):
        with open(p) as f:
            d = json.load(f)
    for sid, s in results["stages"].items():
        new = dict(s, at=results["finished"], sim=results["sim"])
        prev = d["stages"].get(sid, {})
        # Open failures outlive runs: a key that failed stays open until a later run checks it and it passes, so a
        # --fitted run (check left out) or an ERROR run (check never reached) can't clear it (QE PR #43 #1)
        prev_open = prev.get("open_failed", prev.get("failed", []) if prev.get("status") == FAIL else [])
        still = [k for k in prev_open if k not in new.get("passed", []) and k not in new["failed"]]
        new["open_failed"] = new["failed"] = new["failed"] + still  # latest.json = the board's standing state
        if still:
            if new["status"] == PASS:
                new["status"] = FAIL
            new["note"] = "; ".join(x for x in (new.get("note"), "earlier FAIL still open, not retested: "
                                                  + ", ".join(still)) if x)
        d["stages"][sid] = new
    # ... and never replaces the value it measured
    d["metrics"].update({k: v for k, v in results["metrics"].items()
                         if not (v == NOT_TESTED and k in d["metrics"])})
    d["updated"] = results["finished"]
    gate = [str(i) for i in range(6)]  # golden candidates: first time stages 0-5 all passed on real hardware
    # golden candidates need every check of stages 0-5 run: a stage with untested checks doesn't count
    if "first_pass_0_5" not in d and all(d["stages"].get(g, {}).get("status") == PASS
                                          and not d["stages"].get(g, {}).get("sim")
                                          and not d["stages"].get(g, {}).get("untested") for g in gate):
        d["first_pass_0_5"] = results["finished"]
        d["golden_metrics"] = dict(d["metrics"])
    with open(p, "w") as f:
        json.dump(d, f, indent=1, default=str)
