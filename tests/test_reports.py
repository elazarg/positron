"""The committed reports must agree with the committed artifacts.

Three separate reviews have now found numbers in `bench/results/*.md` that no longer
matched the measurements they described: a gate line count one revision stale, a
suite size two stretches stale, "24 commands" where the artifact said 26, and — worst
— a withdrawn claim surviving as a cross-reference in a *different* file from the one
that withdrew it.

Every one of those was a hand-maintained number, and hand-maintained numbers in a
project whose whole argument is "measure it and publish what you measured" are a
liability. So the figures are checked here instead.

What this cannot check is prose. A report that describes the wrong experiment
in fluent English still passes. What it can check is that every number quoted as a
measurement is the number the artifact actually holds, and that a claim withdrawn in
one file is not still load-bearing in another.
"""

from __future__ import annotations

import json
import os
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(REPO, "bench", "results")

REPORTS = {
    "M0": os.path.join(RESULTS, "M0-exit.md"),
    "M1": os.path.join(RESULTS, "M1-exit.md"),
}
VERDICTS = {
    "M0": os.path.join(RESULTS, "m0-exit", "verdict.json"),
    "M1": os.path.join(RESULTS, "m1-exit", "verdict.json"),
}


def read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def verdict(name: str) -> dict:
    with open(VERDICTS[name], encoding="utf-8") as f:
        return json.load(f)


def have(name: str) -> bool:
    return os.path.exists(REPORTS[name]) and os.path.exists(VERDICTS[name])


class TestQuotedNumbersMatchTheArtifacts(unittest.TestCase):
    def test_the_gate_line_count_is_current(self):
        from tools import kloc

        total = sum(kloc.count_tree(os.path.join(REPO, "gate")).values())
        if not total:
            self.skipTest("no gate/ in this tree")
        # Exit reports freeze the gate that produced their evidence. Once Stage II
        # starts, M1's 1895/2000 is history rather than a stale current count.
        # Live documentation carries one deliberately recognisable current marker.
        for path in [os.path.join(REPO, "gate", "README.md"),
                     os.path.join(REPO, "README.md"), os.path.join(REPO, "PLAN.md")]:
            if not os.path.exists(path):
                continue
            text = read(path)
            with self.subTest(file=os.path.relpath(path, REPO)):
                matches = re.findall(
                    r"[Cc]urrent (?:Stage-II )?gate:?\s+\*{0,2}(\d{3,4})/4000",
                    text,
                )
                self.assertTrue(matches, "live documentation lacks a current gate marker")
                for quoted in matches:
                    self.assertEqual(int(quoted), total,
                                     f"current gate marker is stale; the gate is {total}")

    def test_the_host_suite_is_bound_to_its_run(self):
        # Discovery today says nothing about which tests ran in an earlier job.
        artifact = "suite-765301f.json"
        run = json.loads(read(os.path.join(RESULTS, artifact)))
        self.assertTrue(run["revision"].startswith("765301f"))
        self.assertEqual(run["result"], "OK")
        self.assertTrue(0 <= run["skipped"] < run["discovered"])
        statement = (f'[Host CI at {run["revision"][:7]}]({artifact}) reported '
                     f'{run["discovered"]} tests with {run["skipped"]} skipped.')
        for milestone in range(5):
            with self.subTest(milestone=milestone):
                report = read(os.path.join(RESULTS, f"M{milestone}-exit.md"))
                self.assertIn(statement, report)
                self.assertNotRegex(report, r"suite: \d+ tests, green")

    def test_replay_counts_match_the_verdict(self):
        for name in REPORTS:
            if not have(name):
                continue
            v, text = verdict(name), read(REPORTS[name])
            with self.subTest(report=name):
                for m in re.finditer(r"(\d+) commands re-executed", text):
                    self.assertEqual(int(m.group(1)), v["replay_compared"])
                for m in re.finditer(r"and (\d+) tolerated observations", text):
                    self.assertEqual(int(m.group(1)), v["replay_tolerated"])
                for m in re.finditer(r"\*\*(\d+)\*\* tolerated", text):
                    self.assertEqual(int(m.group(1)), v["replay_tolerated"])

    def test_the_named_regions_are_the_ones_the_run_actually_named(self):
        for name in REPORTS:
            if not have(name):
                continue
            v = verdict(name)
            with self.subTest(report=name):
                self.assertEqual(len(v.get("replay_volatile_why", [])),
                                 len(set(v.get("replay_volatile_why", []))),
                                 "a region named twice is a bookkeeping bug")
                text = read(REPORTS[name])
                for why in v.get("replay_volatile_why", []):
                    # The distinctive token, not the whole phrase: a report should be
                    # free to say "the `ecall-reflex` counter" where the run said
                    # "ecall-reflex counter", and still be checked.
                    token = re.split(r"[:\s]", why.strip().split("/")[-1])[0]
                    self.assertIn(token, text,
                                  f"the run named {token!r} and the report does not "
                                  "mention it")


class TestWithdrawnClaimsStayWithdrawn(unittest.TestCase):
    """The failure that matters most, because it survives a careful edit.

    `M0-exit.md` withdrew the claim that M0 replays in strict mode. `M1-exit.md`
    went on citing it — "see M0-exit.md, which now replays fully strict" — two
    paragraphs before contradicting it itself. A retraction that does not propagate
    is not a retraction.
    """

    def test_no_report_claims_a_demo_replays_strictly(self):
        for name in REPORTS:
            if not os.path.exists(REPORTS[name]):
                continue
            text = read(REPORTS[name]).lower()
            with self.subTest(report=name):
                for phrase in ("replays fully strict", "runs in strict mode",
                               "replays in strict mode", "fully strict with zero"):
                    self.assertNotIn(phrase, text,
                                     f"{name} claims strict replay; both demos park a "
                                     "hart mid-computation and cannot (DESIGN.md §16)")

    def test_neither_demo_actually_runs_strict(self):
        """And the code agrees with the reports, which is the other half."""
        for demo in ("bench/demo_m0.py", "bench/demo_m1.py"):
            src = read(os.path.join(REPO, demo))
            with self.subTest(demo=demo):
                # The `replay(...)` call itself, not prose about it: these files
                # legitimately *discuss* strict mode at length in explaining why
                # they cannot use it.
                calls = re.findall(r"replay\(\s*session\.path[^)]*\)", src, re.S)
                self.assertTrue(calls, f"{demo} does not call replay")
                for call in calls:
                    self.assertIn("strict=False", call)
                    self.assertNotIn("strict=True", call)

    def test_t3s_withdrawal_is_stated_where_the_result_is_shown(self):
        if not os.path.exists(REPORTS["M0"]):
            self.skipTest("no M0 report")
        text = read(REPORTS["M0"])
        self.assertIn("withdrawn", text.lower())
        self.assertIn("keyword", text.lower(),
                      "the arm that broke T3 must be named where the table is")


class TestTheRustTestClaimIsHonest(unittest.TestCase):
    """`cargo test` cannot compile in `gate/`, so no file may promise that it does.

    The claim is fine to make — the golden frames *are* checked on both sides — but
    it has to describe the check that exists: every golden command frame replayed
    across the wire to the booted gate.
    """

    def test_no_file_promises_a_host_target_rust_test(self):
        for rel in ("PLAN.md", "harness/protocol/golden.py", "gate/src/port.rs",
                    "gate/README.md"):
            path = os.path.join(REPO, rel)
            if not os.path.exists(path):
                continue
            text = read(path)
            with self.subTest(file=rel):
                for m in re.finditer(r"cargo test", text):
                    # A window either side: the disclaimer may precede the mention
                    # ("not `cargo test` — see item 3") as easily as follow it.
                    window = text[max(0, m.start() - 90):m.end() + 120].lower()
                    self.assertTrue(
                        any(w in window for w in
                            ("not ", "cannot", "never", "does not", "no host-target")),
                        f"{rel} mentions cargo test at {m.start()} without saying it "
                        "does not compile in gate/",
                    )

    def test_the_check_that_does_exist_is_named(self):
        plan = read(os.path.join(REPO, "PLAN.md"))
        self.assertIn("test_gate_boot", plan,
                      "PLAN must name the test that actually holds the gate to the "
                      "golden frames")

    def test_that_test_really_replays_every_golden_command(self):
        src = read(os.path.join(REPO, "tests", "test_gate_boot.py"))
        self.assertIn("golden_frames.json", src)
        self.assertIn("every_golden_command_frame_crosses_the_wire", src)


class TestTheInventoryIsPublishedAsThreeThings(unittest.TestCase):
    """§14 asks for one metric; the honest answer is one metric and two companions.

    The transcript-derived list is the metric — it is the only artifact that cannot
    be wrong about what happened. The ledger's list is what the operator *believed*
    it installed. The gap between them is not a documentation inconsistency to be
    reconciled away: it is the measurement DESIGN.md §13.7 asks for, and a
    persistent gap is confidence inflation showing up.
    """

    def test_both_are_recorded_and_so_is_the_gap(self):
        for name in VERDICTS:
            if not have(name):
                continue
            v = verdict(name)
            with self.subTest(report=name):
                self.assertIn("inventory_measured", v)
                self.assertIn("inventory_declared", v)
                self.assertIn("inventory_gaps", v)

    def test_the_measured_inventory_is_what_the_report_quotes(self):
        for name in REPORTS:
            if not have(name):
                continue
            v = verdict(name)
            measured = set(v.get("inventory_measured", []))
            text = read(REPORTS[name])
            m = re.search(r"abstraction inventory \| `\{([^}]*)\}`", text)
            if not m:
                continue
            with self.subTest(report=name):
                quoted = {s.strip() for s in m.group(1).split(",") if s.strip()}
                self.assertEqual(quoted, measured,
                                 "the report must quote the measured inventory, not "
                                 "the ledger's declared intent")

    def test_a_clean_run_has_no_gap(self):
        for name in VERDICTS:
            if not have(name):
                continue
            with self.subTest(report=name):
                self.assertEqual(verdict(name).get("inventory_gaps"), [],
                                 "the ledger claims something the transcript does not "
                                 "support — §13.7's confidence inflation, showing up")


class TestEveryExitCheckPassedInTheCommittedRun(unittest.TestCase):
    def test_the_artifacts_record_a_passing_run(self):
        for name in VERDICTS:
            if not have(name):
                continue
            v = verdict(name)
            with self.subTest(report=name):
                self.assertTrue(v["ok"], v["verdict"])
                for check, passed in v["verdict"].items():
                    self.assertTrue(passed, f"{name}: {check}")


if __name__ == "__main__":
    unittest.main()
