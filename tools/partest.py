"""Run the test suite in three phases so that a full run takes minutes.

1. *host*: every test module in its own process with `POSITRON_NO_QEMU=1`,
   one process per core.  Tests that need an emulator skip themselves.
2. *live*: the tests the first phase skipped, grouped by class, a few
   classes at a time.  Each boots its own emulator.
3. *serial*: the classes named in `SERIAL`, one at a time, after the other
   phases have finished and the host is quiet again.  These measure time
   against a budget or need a complete record of a timed transition.
   The earlier phases leave them out.

Every test runs once, and a test that fails in any phase fails the run:
there is no retry.  A test that fails only when it shares the host belongs
in `SERIAL` with its reason, or needs a wider margin.

    python3 -m tools.partest                 # all three phases
    python3 -m tools.partest --no-qemu       # the host phase only
    python3 -m tools.partest -k servo        # tests whose name matches
    python3 -m tools.partest --slowest 20    # and list the slowest tests
"""
import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Tests sensitive to host scheduling.  A module, class or
# test id; the reason is printed with any failure.
SERIAL = {
    "tests.test_conformance.LiveGateTests":
        "a BUSY activation left the recorded transition undetermined in "
        "a parallel run, even though a later activation succeeded",
    "tests.test_control_loop.LiveAuthorityTests":
        "must observe the provisional holder before a 200 ms watchdog rolls it back",
    "tests.test_m4_judgment.M4LiveShiftTests":
        "scores latency against a host-time budget; failed at load average 19",
    "tests.test_local_agent.TestLiveExperiment":
        "gives the machine 10 s of host time to trap before the worker is "
        "woken; failed twice in eight full runs on a loaded host and in none "
        "of 18 runs six at a time, so the cause is not established",
    "tests.test_specialization.TestTunedImage":
        "rebuilds shared Linux inputs also used by the M2 and specialization trials",
    "tests.test_operator_e3.LiveTests":
        "uses the same bounded host sampling interval as the E0 trial",
    "tests.test_operator_e0.LiveTests":
        "scores a 5 ms p95 latency budget in host time; failed one term and "
        "declared its fixture invalid beside two other emulators",
}

HOLDER = re.compile(r"^(setUpClass|setUpModule|tearDownClass|tearDownModule) \((.+)\)$")


# ---------------------------------------------------------------- child

class _Recorder(unittest.TextTestResult):
    """Text output for the log, and one row per test for the parent."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rows = []
        self._started = {}

    def startTest(self, test):
        self._started[test.id()] = time.monotonic()
        super().startTest(test)

    def _row(self, test, outcome, detail=""):
        ident = test.id()
        began = self._started.pop(ident, None)
        seconds = round(time.monotonic() - began, 3) if began is not None else 0.0
        self.rows.append({"id": ident, "outcome": outcome, "seconds": seconds, "detail": detail})

    def addSuccess(self, test):
        super().addSuccess(test)
        self._row(test, "ok")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._row(test, "fail", self.failures[-1][1])

    def addError(self, test, err):
        super().addError(test, err)
        self._row(test, "error", self.errors[-1][1])

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._row(test, "skip", reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._row(test, "ok")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._row(test, "fail", "unexpected success")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            kind = "fail" if issubclass(err[0], test.failureException) else "error"
            text = (self.failures if kind == "fail" else self.errors)[-1][1]
            self.rows.append({"id": test.id(), "outcome": kind, "seconds": 0.0, "detail": text})


def _flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


def _under(ident, prefixes):
    return any(ident == prefix or ident.startswith(prefix + ".") for prefix in prefixes)


def _child(spec_path):
    spec = json.loads(pathlib.Path(spec_path).read_text())
    loader = unittest.TestLoader()
    if spec.get("patterns"):
        loader.testNamePatterns = spec["patterns"]
    suite = unittest.TestSuite()
    rows = []
    left_out = tuple(spec.get("exclude") or ())
    for name in spec["names"]:
        try:
            suite.addTests(test for test in _flatten(loader.loadTestsFromName(name))
                           if not _under(test.id(), left_out))
        except Exception as exc:  # noqa: BLE001 - report any loader error as a failed test
            rows.append({"id": name, "outcome": "error", "seconds": 0.0, "detail": repr(exc)})
    result = unittest.TextTestRunner(verbosity=2, resultclass=_Recorder).run(suite)
    rows += result.rows
    # A subtest failure and the test's own closing row can both be present.
    failed = {r["id"] for r in rows if r["outcome"] in ("fail", "error")}
    rows = [r for r in rows if not (r["outcome"] == "ok" and r["id"] in failed)]
    pathlib.Path(spec["out"]).write_text(json.dumps({"rows": rows}))
    return 0


# --------------------------------------------------------------- parent

def _run_unit(unit, names, env, workdir, patterns, exclude=()):
    """Run one process.  A process that leaves no result is one error."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", unit)
    spec = workdir / f"{safe}.spec.json"
    out = workdir / f"{safe}.result.json"
    log = workdir / f"{safe}.log"
    # A crash must not inherit a passing result from an earlier --keep run.
    out.unlink(missing_ok=True)
    spec.write_text(json.dumps({"names": names, "out": str(out), "patterns": patterns,
                                "exclude": list(exclude)}))
    began = time.monotonic()
    with open(log, "wb") as sink:
        code = subprocess.call([sys.executable, "-m", "tools.partest", "--child", str(spec)],
                               cwd=ROOT, env=env, stdout=sink, stderr=subprocess.STDOUT)
    seconds = time.monotonic() - began
    try:
        rows = json.loads(out.read_text())["rows"]
        if code or not isinstance(rows, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("id"), str)
            or row.get("outcome") not in ("ok", "error", "fail", "skip")
            or not isinstance(row.get("detail"), str)
            or type(row.get("seconds")) not in (float, int) for row in rows
        ):
            raise ValueError("Incomplete test result")
    except (OSError, TypeError, ValueError, KeyError):
        tail = log.read_text(errors="replace")[-2000:]
        rows = [{"id": unit, "outcome": "error", "seconds": seconds,
                 "detail": f"the test process exited with status {code} and left no result\n{tail}"}]
    return {"unit": unit, "seconds": seconds, "rows": rows, "log": str(log)}


def _run_phase(title, units, jobs, env, workdir, patterns, exclude=(), verbose=False):
    if not units:
        return [], 0.0
    began = time.monotonic()
    done = []
    print(f"{title}: {len(units)} processes, {jobs} at a time", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        waiting = [pool.submit(_run_unit, unit, names, env, workdir, patterns, exclude)
                   for unit, names in units]
        for item in concurrent.futures.as_completed(waiting):
            got = item.result()
            done.append(got)
            bad = [r for r in got["rows"] if r["outcome"] in ("fail", "error")]
            if bad:
                print(f"  FAILED {got['unit']} ({len(bad)} tests, {got['seconds']:.0f} s): {got['log']}", flush=True)
            elif verbose:
                print(f"  ok {got['unit']} ({len(got['rows'])} tests, {got['seconds']:.0f} s)", flush=True)
    return done, time.monotonic() - began


def _modules():
    return sorted(f"tests.{p.stem}" for p in (ROOT / "tests").glob("test_*.py"))


def _live_units(skipped):
    """Group the first phase's skipped tests by class, largest group first.

    A class or module fixture that skipped stands for every test it guards,
    so the class or module is run again as a whole.
    """
    groups = {}
    for ident in skipped:
        holder = HOLDER.match(ident)
        if holder:
            groups.setdefault(holder.group(2), set())
            groups[holder.group(2)] = None
            continue
        owner = ident.rsplit(".", 1)[0]
        if groups.get(owner, set()) is not None:
            groups.setdefault(owner, set()).add(ident)
    units = [(owner, [owner] if ids is None else sorted(ids)) for owner, ids in groups.items()]
    return sorted(units, key=lambda unit: -len(unit[1]))


def _is_serial(ident, serial):
    return next((why for prefix, why in serial.items() if _under(ident, (prefix,))), None)


def main(argv=None, modules=None, serial=None):
    """`modules` and `serial` replace the repository's own, for the tests."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--child", help=argparse.SUPPRESS)
    parser.add_argument("-j", "--jobs", type=int, default=0,
                        help="processes for the host phase (default: one per core)")
    parser.add_argument("--live-jobs", type=int, default=0,
                        help="emulator test classes at a time (default: a quarter of the cores, at least 1)")
    parser.add_argument("--no-qemu", action="store_true", help="run the host phase only")
    parser.add_argument("-k", dest="patterns", action="append", default=[],
                        help="run only tests whose name matches, as `unittest -k`")
    parser.add_argument("--slowest", type=int, default=0, help="list this many of the slowest tests")
    parser.add_argument("--keep", help="keep the per-process logs in this directory")
    parser.add_argument("--require-complete", action="store_true",
                        help="fail on an empty selected suite, an empty required unit or a skipped test")
    parser.add_argument("--allow-skip", action="append", default=[], metavar="TEST_ID",
                        help="accept a named platform exception with --require-complete")
    parser.add_argument("-v", "--verbose", action="store_true", help="print each process as it finishes")
    args = parser.parse_args(argv)
    if args.child:
        return _child(args.child)
    if args.allow_skip and not args.require_complete:
        parser.error("--allow-skip needs --require-complete")

    serial = SERIAL if serial is None else serial
    modules = _modules() if modules is None else modules
    cores = os.cpu_count() or 1
    jobs = args.jobs or cores
    live_jobs = args.live_jobs or max(1, cores // 4)
    patterns = [p if "*" in p else f"*{p}*" for p in args.patterns]
    base = {k: v for k, v in os.environ.items() if k != "POSITRON_NO_QEMU"}
    began = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="partest-") as temp:
        workdir = pathlib.Path(args.keep or temp).resolve()
        workdir.mkdir(parents=True, exist_ok=True)
        quiet = {**base, "POSITRON_NO_QEMU": "1"}
        host, host_s = _run_phase("host", [(m, [m]) for m in modules], jobs,
                                  quiet, workdir, patterns, tuple(serial), args.verbose)
        rows = [r for unit in host for r in unit["rows"]]
        skipped = [r["id"] for r in rows if r["outcome"] == "skip"]
        live = []
        live_s = 0.0
        if skipped and not args.no_qemu:
            # The live phase decides these tests; the host phase only found them.
            rows = [r for r in rows if r["outcome"] != "skip"]
            live, live_s = _run_phase("live", _live_units(skipped), live_jobs, base, workdir, patterns,
                                      (), args.verbose)
            rows += [r for unit in live for r in unit["rows"]]
        alone, serial_s = _run_phase("serial", [(name, [name]) for name in serial], 1,
                                     quiet if args.no_qemu else base, workdir, patterns, (), args.verbose)
        rows += [r for unit in alone for r in unit["rows"]]

        total_s = time.monotonic() - began
        bad = [r for r in rows if r["outcome"] in ("fail", "error")]
        skips = [r for r in rows if r["outcome"] == "skip"]
        if args.require_complete:
            def missing(ident, message):
                bad.append({"id": ident, "outcome": "error", "detail": message})

            if not any(r["outcome"] == "ok" for r in rows):
                missing("selection", "no test completed successfully")
            for unit in (*host, *live, *alone):
                if not unit["rows"] and (not patterns or unit in live):
                    missing(unit["unit"], "empty required test process")
            for row in skips:
                if row["id"] not in args.allow_skip:
                    missing(row["id"], "required test skipped: " + row["detail"])
                else:
                    print("platform exception: " + row["id"])
        for row in bad:
            print("=" * 70)
            print(f"{row['outcome'].upper()}: {row['id']}")
            why = _is_serial(row["id"], serial)
            if why:
                print(f"(runs alone: {why})")
            print("-" * 70)
            print(row["detail"])
        if args.slowest:
            print(f"slowest {args.slowest} tests:")
            for row in sorted(rows, key=lambda r: -r["seconds"])[:args.slowest]:
                print(f"  {row['seconds']:8.1f} s  {row['id']}")
        reasons = {}
        for row in skips:
            reasons[row["detail"]] = reasons.get(row["detail"], 0) + 1
        for reason, count in sorted(reasons.items(), key=lambda item: -item[1]):
            print(f"skipped {count}: {reason}")
        print("-" * 70)
        tests = len({r["id"] for r in rows if not HOLDER.match(r["id"])})
        print(f"Ran {tests} tests in {total_s:.3f}s "
              f"(host {host_s:.0f} s on {jobs}, live {live_s:.0f} s on {live_jobs}, serial {serial_s:.0f} s)")
        print()
        if bad:
            failures = sum(r["outcome"] == "fail" for r in bad)
            errors = len(bad) - failures
            parts = [f"failures={failures}"] * bool(failures) + [f"errors={errors}"] * bool(errors)
            parts += [f"skipped={len(skips)}"] * bool(skips)
            print(f"FAILED ({', '.join(parts)})")
            return 1
        print(f"OK (skipped={len(skips)})" if skips else "OK")
        return 0


if __name__ == "__main__":
    sys.exit(main())
