"""The parallel test runner: every test runs once, and nothing is retried.

A runner that splits a suite across processes can lose tests without anyone
noticing, so most of these run it on a small suite that writes down each test
it executes.
"""
import contextlib
import io
import os
import pathlib
import tempfile
import textwrap
import unittest
from unittest import mock

from tools import partest

SUITE = '''
import os, unittest

def mark(name):
    with open(os.environ["PT_MARKS"], "a") as f:
        f.write(name + "\\n")

LIVE = unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")

class Plain(unittest.TestCase):
    def test_one(self): mark("Plain.test_one")
    def test_two(self): mark("Plain.test_two")

@LIVE
class Live(unittest.TestCase):
    def test_boots(self): mark("Live.test_boots")

class Mixed(unittest.TestCase):
    def test_host(self): mark("Mixed.test_host")
    @LIVE
    def test_live(self): mark("Mixed.test_live")

class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("POSITRON_NO_QEMU"):
            raise unittest.SkipTest("needs the emulator")
    def test_a(self): mark("Fixture.test_a")
    def test_b(self): mark("Fixture.test_b")

class Timed(unittest.TestCase):
    def test_budget(self): mark("Timed.test_budget " + os.environ.get("POSITRON_NO_QEMU", "live"))

class TimedAlso(unittest.TestCase):
    """A name that begins like a serial one and is not one."""
    def test_other(self): mark("TimedAlso.test_other")

class NeverRuns(unittest.TestCase):
    @unittest.skip("not on this host")
    def test_absent(self): mark("NeverRuns.test_absent")
'''

BROKEN = '''
import os, unittest
from pt_suite import LIVE, mark

class Host(unittest.TestCase):
    def test_passes(self): mark("Host.test_passes")
    def test_fails(self):
        mark("Host.test_fails")
        self.assertEqual(1, 2)
    def test_raises(self):
        mark("Host.test_raises")
        raise RuntimeError("boom")

@LIVE
class Emulated(unittest.TestCase):
    def test_fails_live(self):
        mark("Emulated.test_fails_live")
        self.fail("the machine answered wrongly")
'''

DIES = '''
import os, unittest

class Dies(unittest.TestCase):
    def test_takes_the_process_with_it(self):
        os._exit(7)
'''

EVERY = ["Fixture.test_a", "Fixture.test_b", "Live.test_boots", "Mixed.test_host", "Mixed.test_live",
         "Plain.test_one", "Plain.test_two", "Timed.test_budget live", "TimedAlso.test_other"]


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = pathlib.Path(temp.name)
        for name, text in (("pt_suite", SUITE), ("pt_broken", BROKEN), ("pt_dies", DIES)):
            (self.dir / f"{name}.py").write_text(textwrap.dedent(text))
        self.marks = self.dir / "marks"
        self.marks.write_text("")
        path = os.pathsep.join(filter(None, [str(self.dir), os.environ.get("PYTHONPATH", "")]))
        patch = mock.patch.dict(os.environ, {"PYTHONPATH": path, "PT_MARKS": str(self.marks)})
        patch.start()
        self.addCleanup(patch.stop)

    def run_suite(self, *argv, modules=("pt_suite",), serial=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = partest.main(["-j", "2", "--live-jobs", "2", *argv], modules=list(modules),
                                serial={"pt_suite.Timed": "measures time"} if serial is None else serial)
        return code, out.getvalue(), sorted(self.marks.read_text().split("\n")[:-1])

    def test_every_test_runs_exactly_once_across_the_three_phases(self):
        code, out, marks = self.run_suite()
        self.assertEqual(code, 0, out)
        self.assertEqual(marks, EVERY)
        self.assertIn("Ran 10 tests", out)
        self.assertIn("OK (skipped=1)", out)
        self.assertIn("skipped 1: not on this host", out)

    def test_a_serial_class_runs_alone_and_with_the_emulator_allowed(self):
        code, out, marks = self.run_suite("-v")
        self.assertEqual(code, 0, out)
        self.assertIn("Timed.test_budget live", marks)
        after = out[out.index("serial: 1 processes"):]
        self.assertIn("ok pt_suite.Timed (1 tests", after)
        self.assertNotIn("TimedAlso", after)

    def test_without_the_emulator_the_live_tests_are_skipped_and_counted(self):
        code, out, marks = self.run_suite("--no-qemu")
        self.assertEqual(code, 0, out)
        self.assertEqual(marks, ["Mixed.test_host", "Plain.test_one", "Plain.test_two",
                                 "Timed.test_budget 1", "TimedAlso.test_other"])
        self.assertIn("skipped 2: POSITRON_NO_QEMU is set", out)
        self.assertIn("skipped 1: needs the emulator", out)

    def test_a_name_pattern_selects_tests_in_every_phase(self):
        code, out, marks = self.run_suite("-k", "Mixed")
        self.assertEqual(code, 0, out)
        self.assertEqual(marks, ["Mixed.test_host", "Mixed.test_live"])
        self.assertIn("Ran 2 tests", out)

    def test_failures_in_any_phase_fail_the_run_and_nothing_is_run_twice(self):
        code, out, marks = self.run_suite(modules=("pt_suite", "pt_broken"))
        self.assertEqual(code, 1, out)
        self.assertEqual(marks, sorted(EVERY + ["Emulated.test_fails_live", "Host.test_fails",
                                                "Host.test_passes", "Host.test_raises"]))
        self.assertIn("FAILED (failures=2, errors=1, skipped=1)", out)
        self.assertIn("FAIL: pt_broken.Emulated.test_fails_live", out)
        self.assertIn("the machine answered wrongly", out)
        self.assertIn("ERROR: pt_broken.Host.test_raises", out)
        self.assertIn("RuntimeError: boom", out)

    def test_a_test_process_that_dies_is_an_error_and_the_rest_still_count(self):
        code, out, marks = self.run_suite(modules=("pt_suite", "pt_dies"))
        self.assertEqual(code, 1, out)
        self.assertEqual(marks, EVERY)
        self.assertIn("ERROR: pt_dies", out)
        self.assertIn("exited with status 7 and left no result", out)

    def test_keep_does_not_reuse_an_old_result_for_a_dead_process(self):
        result = self.dir / "pt_dies.result.json"
        result.write_text('{"rows":[]}')
        code, out, _ = self.run_suite("--keep", str(self.dir), modules=("pt_dies",), serial={})
        self.assertEqual(code, 1, out)
        self.assertIn("exited with status 7", out)
        self.assertFalse(result.exists())

    def test_strict_rejects_an_unexpected_skip_and_accepts_only_the_named_test(self):
        args = ("--require-complete", "--allow-skip")
        code, out, _ = self.run_suite(*args, "pt_suite.NeverRuns")
        self.assertEqual(code, 1, out)
        self.assertIn("required test skipped: not on this host", out)
        code, out, _ = self.run_suite(*args, "pt_suite.NeverRuns.test_absent")
        self.assertEqual(code, 0, out)
        self.assertIn("platform exception: pt_suite.NeverRuns.test_absent", out)

    def test_strict_rejects_empty_filters_and_empty_modules(self):
        code, out, _ = self.run_suite("--require-complete", "-k", "absent_name")
        self.assertEqual(code, 1, out)
        self.assertIn("no test completed", out)
        (self.dir / "pt_empty.py").write_text("")
        code, out, _ = self.run_suite("--require-complete", modules=("pt_suite", "pt_empty"))
        self.assertEqual(code, 1, out)
        self.assertIn("empty required test process", out)
        code, out, _ = self.run_suite("--require-complete", "-k", "Mixed")
        self.assertEqual(code, 0, out)

    def test_a_module_that_does_not_import_is_an_error(self):
        (self.dir / "pt_typo.py").write_text("import no_such_module_anywhere\n")
        code, out, _ = self.run_suite(modules=("pt_suite", "pt_typo"))
        self.assertEqual(code, 1, out)
        self.assertIn("no_such_module_anywhere", out)

    def test_a_serial_name_that_no_longer_exists_fails_the_run(self):
        """Otherwise renaming a class would quietly drop it from the suite."""
        code, out, _ = self.run_suite(serial={"pt_suite.Renamed": "measures time"})
        self.assertEqual(code, 1, out)
        self.assertIn("pt_suite.Renamed", out)

    def test_a_failure_in_a_serial_class_prints_why_it_runs_alone(self):
        code, out, _ = self.run_suite(modules=("pt_broken",), serial={"pt_broken.Host": "measures time"})
        self.assertEqual(code, 1, out)
        self.assertIn("(runs alone: measures time)", out)


class GroupingTests(unittest.TestCase):
    def test_a_prefix_matches_whole_names_only(self):
        self.assertTrue(partest._under("tests.a.B.test_x", ("tests.a.B",)))
        self.assertTrue(partest._under("tests.a.B", ("tests.a.B",)))
        self.assertFalse(partest._under("tests.a.BC.test_x", ("tests.a.B",)))
        self.assertFalse(partest._under("tests.a", ("tests.a.B",)))

    def test_skipped_tests_are_grouped_by_class_and_a_skipped_fixture_takes_the_class(self):
        units = dict(partest._live_units([
            "tests.m.A.test_1", "tests.m.A.test_2", "tests.m.B.test_1",
            "tests.m.C.test_1", "setUpClass (tests.m.C)", "setUpModule (tests.n)"]))
        self.assertEqual(units, {"tests.m.A": ["tests.m.A.test_1", "tests.m.A.test_2"],
                                 "tests.m.B": ["tests.m.B.test_1"],
                                 "tests.m.C": ["tests.m.C"], "tests.n": ["tests.n"]})

    def test_every_class_this_repository_runs_alone_exists_and_says_why(self):
        for name, reason in partest.SERIAL.items():
            with self.subTest(name=name):
                self.assertGreater(unittest.defaultTestLoader.loadTestsFromName(name).countTestCases(), 0)
                self.assertGreater(len(reason), 20)

    def test_every_test_file_is_a_host_phase_module(self):
        found = {f"tests.{p.stem}" for p in pathlib.Path(partest.ROOT, "tests").glob("test_*.py")}
        self.assertEqual(set(partest._modules()), found)
        self.assertIn("tests.test_partest", found)


class CommandTests(unittest.TestCase):
    """`./positron test` reaches the three-phase runner unless told otherwise."""

    def argv(self, *words):
        from harness import cli

        with mock.patch.object(cli.subprocess, "call", return_value=0) as call:
            self.assertEqual(cli.main(["test", *words]), 0)
        (argv,), kwargs = call.call_args
        return argv[1:], kwargs["env"]

    def test_the_default_is_the_three_phase_runner(self):
        argv, _ = self.argv()
        self.assertEqual(argv, ["-m", "tools.partest"])

    def test_options_reach_the_runner(self):
        argv, _ = self.argv("servo", "--no-qemu", "-j", "4", "--live-jobs", "2", "--slowest", "9",
                            "--keep", "run/logs", "-v")
        self.assertEqual(argv, ["-m", "tools.partest", "--no-qemu", "-j", "4", "--live-jobs", "2",
                                "--slowest", "9", "--keep", "run/logs", "-k", "servo", "-v"])

    def test_serial_is_plain_discovery_with_the_emulator_switch_in_the_environment(self):
        argv, env = self.argv("--serial", "--no-qemu", "servo")
        self.assertEqual(argv, ["-m", "unittest", "discover", "-s", "tests", "-t", ".", "-k", "servo"])
        self.assertEqual(env["POSITRON_NO_QEMU"], "1")


if __name__ == "__main__":
    unittest.main()
