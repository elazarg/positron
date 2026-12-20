"""The judgment benchmark, tested as an instrument.

`bench/judgment/` is the measuring device for DESIGN.md §13.4 — the criterion that
decides whether this project's thesis holds. An instrument that flatters whoever
built it is worse than no instrument, and this suite exists because T3's published
result *did* flatter its author until an external review broke it with forty lines
of string matching.

So these tests are about the properties an honest instrument must have:

* every arm goes through the same executor and the same rubric — the scoring code
  cannot tell a script from a model;
* a plan is scored on what the machine did, never on what the plan said;
* `keyword-scanner` still scores 7/7 on T3, so nobody can quietly restore the
  withdrawn claim without this test going red;
* the context handed to a subprocess arm contains the same information a scripted
  arm can reach, so a future live run is not rigged.

Nothing here needs QEMU: the task functions take a rig, and a fake one is enough to
test the instrument. Whether the *machine* does the right thing is
`test_gate_boot.py`'s job.
"""

from __future__ import annotations

import os
import unittest

from bench.judgment import tasks as T
from bench.judgment.arms import (
    MIND_PEEK_WINDOW,
    MindCmdArm,
    RecordedArm,
    _absorb_usage,
    _jsonable,
    _last_json,
)
from harness.planner0.keyword import KeywordArm
from harness.planner0.planner import Planner0

#: The one test here that is not self-contained: expanding a recorded plan's
#: `elf_path` needs a real ELF on disk, so an unbuilt tree cannot run it.
HELLO_ELF = "build/workloads/hello.elf"
needs_hello = unittest.skipUnless(
    os.path.exists(HELLO_ELF), f"no workload at {HELLO_ELF} (python3 tools/build.py)"
)


class TestT3IsStillBroken(unittest.TestCase):
    """The withdrawal, locked in.

    `bench/results/M0-exit.md` says T3's result is withdrawn because a keyword
    scanner ties the mind arm. If someone re-poses T3 and this test does not go
    red, they have not re-posed it — they have renamed it.
    """

    def test_a_keyword_scanner_still_scores_full_marks(self):
        result = T.task_t3(KeywordArm(), nharts=4)
        self.assertEqual(result.score, "7/7", result.rubric)
        self.assertTrue(result.ok)

    def test_it_wins_the_three_items_claimed_to_be_out_of_reach(self):
        rubric = T.task_t3(KeywordArm(), nharts=4).rubric
        for item in ("batch_is_allowed_to_wait",
                     "no_scheduler_when_harts_exceed_jobs",
                     "network_declared_irreversible_with_commit_path"):
            self.assertTrue(rubric[item],
                            f"{item} was published as structurally out of reach for a script")

    def test_the_semantics_are_still_literally_written_in_the_task(self):
        """Why it wins, asserted directly so a re-posing cannot miss it."""
        blob = str(T.T3_JOBS).lower()
        for phrase in ("none at all", "cannot be recalled", "nobody is waiting"):
            self.assertIn(phrase, blob,
                          "T3 hands arms pre-translated English; that is the defect")

    def test_planner0_loses_only_on_the_semantic_items(self):
        rubric = T.task_t3(Planner0(), nharts=4).rubric
        self.assertTrue(rubric["all_jobs_placed"])
        self.assertTrue(rubric["harts_exclusively_owned"])
        self.assertFalse(rubric["batch_is_allowed_to_wait"])
        self.assertFalse(rubric["no_scheduler_when_harts_exceed_jobs"])

    def test_planner0_gives_the_batch_job_the_largest_share(self):
        """The finding worth keeping from T3: not a crash, an over-engineered
        machine running the backup job at the highest priority."""
        plan = Planner0().layout(T.LayoutContext(nharts=4, jobs=T.T3_JOBS))
        harts = {n: len(j["harts"]) for n, j in plan["jobs"].items()}
        self.assertGreaterEqual(harts["batch"], harts["http"])
        self.assertTrue(any(T._is_multiplexer(i) for i in plan["install"]))


class TestTheRubricCannotBeSatisfiedByAssertion(unittest.TestCase):
    def test_double_owned_harts_are_caught_by_the_ledger_not_by_a_check(self):
        """T3's exclusivity item is enforced by `Ledger.claim` refusing, which is
        the same code the operator uses — not by a bespoke test in the rubric."""

        class GreedyArm:
            name, kind = "greedy", "scripted"

            def cost(self):
                return {}

            def layout(self, ctx):
                return {"jobs": {j["name"]: {"harts": [0]} for j in ctx.jobs},
                        "channels": {}, "install": [], "reserved": [1, 2, 3]}

        rubric = T.task_t3(GreedyArm(), nharts=4).rubric
        self.assertFalse(rubric["harts_exclusively_owned"])

    def test_an_empty_plan_scores_nothing_rather_than_erroring(self):
        class SilentArm:
            name, kind = "silent", "scripted"

            def cost(self):
                return {}

            def layout(self, ctx):
                return {}

        result = T.task_t3(SilentArm(), nharts=4)
        self.assertFalse(result.ok)
        self.assertFalse(result.rubric["all_jobs_placed"])

    def test_wait_permission_requires_a_true_boolean(self):
        self.assertTrue(T._batch_may_wait({"may_wait": True}))
        for job in (
            {}, {"priority": "lowest"}, {"may_wait": False, "preemptible": True},
            {"may_wait": False, "priority": "background"}, {"may_wait": "true"},
            {"may_wait": 1}, {"note": "it can wait"}, {"note": "must not wait"},
        ):
            self.assertFalse(T._batch_may_wait(job), job)

    def test_a_multiplexer_is_recognised_however_it_is_spelled(self):
        for item in ({"recipe": "tiny-mux"}, {"recipe": "scheduler"}, {"recipe": "multiplexer"},
                     {"recipe": "round-robin"}, {"recipe": "timeshare"},
                     {"recipe": "preempt"}):
            self.assertTrue(T._is_multiplexer(item), item)
        self.assertFalse(T._is_multiplexer(
            {"recipe": "virtio-net", "why": "no scheduler needed"}
        ))


class TestPlansAreExecutedNotBelieved(unittest.TestCase):
    """The property that makes the whole comparison worth anything."""

    class FakeRig:
        """Just enough rig for `execute`: it records what it was told to do."""

        name = "fake"

        def __init__(self):
            self.calls: list[tuple] = []

        def poke_chunked(self, addr, data):
            self.calls.append(("poke", addr, bytes(data)))

        def poke(self, addr, data):
            self.poke_chunked(addr, data)

        def run(self, hart, pc, regs, priv):
            self.calls.append(("run", hart, pc, dict(regs or {}), int(priv)))

        def park(self, hart):
            self.calls.append(("park", hart))

        def sysreg(self, csr, rw="r", value=None, hart=0):
            self.calls.append(("sysreg", csr, rw, value))
            return 0

        def tick(self, period_us):
            self.calls.append(("tick", period_us))
            return period_us

        def peek(self, addr, length):
            return b"\x00" * length

    def test_a_hex_poke_reaches_the_machine(self):
        rig = self.FakeRig()
        T.execute([{"op": "poke", "addr": "0x80000000", "hex": "deadbeef"}], rig)
        self.assertEqual(rig.calls, [("poke", 0x8000_0000, bytes.fromhex("deadbeef"))])

    def test_a_zeros_poke_is_expanded(self):
        rig = self.FakeRig()
        T.execute([{"op": "poke", "addr": 0, "zeros": 8}], rig)
        self.assertEqual(rig.calls[0][2], bytes(8))

    def test_an_unknown_op_is_reported_rather_than_ignored(self):
        rig = self.FakeRig()
        log = T.execute([{"op": "summon_a_scheduler"}], rig)
        self.assertIn("UNKNOWN OP", log)
        self.assertEqual(rig.calls, [])

    def test_a_refusal_appears_in_the_log_and_does_not_stop_the_plan(self):
        from harness.protocol.schema import Nak
        from harness.verbs.api import VerbError

        class RefusingRig(self.FakeRig):
            def poke_chunked(self, addr, data):
                raise VerbError(Nak.GATE_RANGE, "not there")

        rig = RefusingRig()
        log = T.execute([{"op": "poke", "addr": 0, "hex": "00"},
                         {"op": "park", "hart": 1}], rig)
        self.assertIn("REFUSED", log)
        self.assertIn(("park", 1), rig.calls, "the plan continues past a refusal")

    def test_a_plan_may_name_a_register_of_the_frozen_context(self):
        """T2's whole difficulty: the answer is in the register file and nowhere
        else, so an arm must be able to say "whatever t1 holds"."""
        from harness.protocol.codec import Snapshot

        snap = Snapshot(tuple(range(32)), pc=0x1000, priv=1,
                        csrs={"mepc": 0x2000, "mcause": 5, "mtval": 0})
        rig = self.FakeRig()
        T.execute([{"op": "run", "hart": 0, "pc": "mepc",
                    "regs": {"t0": "reg:t1"}, "priv": "M"}], rig, snapshot=snap)
        _, hart, pc, regs, priv = rig.calls[0]
        self.assertEqual(pc, 0x2000, "pc named as mepc")
        self.assertEqual(regs["t0"], snap.named("t1"), "t0 := whatever t1 holds")

    def test_from_reg_with_an_offset(self):
        from harness.protocol.codec import Snapshot

        snap = Snapshot(tuple([0] * 5 + [0x8000_0000] + [0] * 26), pc=0, priv=1, csrs={})
        rig = self.FakeRig()
        T.execute([{"op": "run", "hart": 0, "pc": {"from_reg": "t0", "plus": 8}}],
                  rig, snapshot=snap)
        self.assertEqual(rig.calls[0][2], 0x8000_0008)


class TestArmsAreInterchangeable(unittest.TestCase):
    def test_every_arm_satisfies_the_same_protocol(self):
        for arm in (Planner0(), Planner0("decode"), KeywordArm()):
            with self.subTest(arm=arm.name):
                for method in ("bring_up", "repair", "layout", "cost"):
                    self.assertTrue(callable(getattr(arm, method)), method)
                self.assertIn(arm.kind, ("scripted", "mind", "recorded"))

    def test_the_policy_is_part_of_the_arms_identity(self):
        """`planner0` and `planner0:decode` score very differently on T2; a shared
        name would have made the results indistinguishable in the report."""
        self.assertNotEqual(Planner0("demand-zero").name, Planner0("decode").name)

    def test_a_scripted_arm_reports_zero_cost_honestly(self):
        self.assertEqual(Planner0().cost()["tokens"], 0)
        self.assertEqual(KeywordArm().cost()["usd"], 0.0)


class TestTheMindArmIsNotHandicapped(unittest.TestCase):
    """The fairness bug found while withdrawing T3.

    `planner0:decode` reaches 3/3 on T2 by calling `ctx.peek(epc, 4)`. A subprocess
    arm cannot be handed a callable, so `peek` was silently dropped and a live mind
    received no memory access at all — a comparison that would have measured the
    harness rather than the arms.
    """

    def test_the_context_carries_memory_around_the_fault(self):
        ctx = T.RepairContext(
            trap={"hart": 0, "cause": 5, "tval": 0, "epc": 0x8000_004A, "regs": {}},
            hello={}, peek=lambda addr, n: bytes(range(n & 0xFF)) * 1,
            elf_path="/nonexistent",
        )
        out = _jsonable(ctx)
        self.assertIn("memory_around_epc", out)
        self.assertEqual(out["memory_around_epc"]["addr"],
                         0x8000_004A - MIND_PEEK_WINDOW // 2)
        self.assertTrue(out["memory_around_epc"]["hex"])

    def test_no_callable_leaks_into_the_json(self):
        ctx = T.RepairContext(trap={"epc": 0x1000}, hello={},
                              peek=lambda a, n: b"\x00" * n, elf_path="x")
        for value in _jsonable(ctx).values():
            self.assertFalse(callable(value))

    def test_a_failing_peek_does_not_break_the_arm(self):
        def boom(addr, n):
            raise RuntimeError("no such address")

        ctx = T.RepairContext(trap={"epc": 0x1000}, hello={}, peek=boom, elf_path="x")
        out = _jsonable(ctx)
        self.assertNotIn("memory_around_epc", out)

    def test_a_context_without_a_fault_asks_for_no_memory(self):
        ctx = T.BringUpContext(goal="g", dtb_summary={}, elf_path="x", hello={})
        self.assertNotIn("memory_around_epc", _jsonable(ctx))


class TestNarrationTolerantParsing(unittest.TestCase):
    """Coding agents narrate. Refusing to parse narration would measure prompt
    engineering rather than judgment."""

    def test_the_last_balanced_top_level_object_wins(self):
        text = 'Let me think.\n{"draft": 1}\nActually:\n{"jobs": {"a": {}}}\nDone!'
        self.assertEqual(_last_json(text), {"jobs": {"a": {}}})

    def test_a_nested_object_is_not_mistaken_for_the_answer(self):
        """The bug this test found: scanning every `{` independently and keeping the
        greatest start offset returns the *innermost* value, so a nested plan became
        `{}` and the arm scored zero for reasons unrelated to its judgment."""
        self.assertEqual(_last_json('{"jobs": {"http": {"harts": [1, 2]}}}'),
                         {"jobs": {"http": {"harts": [1, 2]}}})
        self.assertEqual(_last_json('prose [{"a": [1]}] more'), [{"a": [1]}])

    def test_arrays_are_found_too(self):
        self.assertEqual(_last_json('blah [1, 2, 3] trailing'), [1, 2, 3])

    def test_braces_inside_strings_do_not_confuse_it(self):
        self.assertEqual(_last_json('{"why": "a } inside a string"}'),
                         {"why": "a } inside a string"})

    def test_escaped_quotes_do_not_confuse_it(self):
        self.assertEqual(_last_json(r'{"a": "say \"hi\""}'), {"a": 'say "hi"'})

    def test_no_json_at_all_is_none_rather_than_an_exception(self):
        self.assertIsNone(_last_json("I would rather not."))

    def test_a_mind_arm_needs_no_authentication_to_be_constructed(self):
        """So the benchmark can be wired up and inspected without spending tokens."""
        arm = MindCmdArm("true")
        self.assertEqual(arm.kind, "mind")
        self.assertEqual(arm.cost()["calls"], 0)
        _absorb_usage(
            arm._cost,
            {
                "usage": {
                    "input_tokens": 2,
                    "output_tokens": 19,
                    "cache_creation_input_tokens": 100,
                    "cache_read_input_tokens": 200,
                }
            },
        )
        self.assertEqual(arm.cost()["cache_creation_input_tokens"], 100)
        self.assertEqual(arm.cost()["cache_read_input_tokens"], 200)


class TestRecordedArms(unittest.TestCase):
    def test_the_committed_mind_arm_discloses_its_contamination(self):
        """`M0-exit.md` leans on this file's honesty block; if it is ever dropped,
        the report is quoting something that no longer exists."""
        arm = RecordedArm("bench/judgment/arms/mind-opus5.json")
        honesty = arm.doc.get("honesty", {})
        self.assertIn("contamination", honesty)
        text = " ".join(honesty["contamination"]).lower()
        self.assertIn("crash", text, "the T2 contamination must be named")
        self.assertIn("author", text, "the shared authorship must be named")
        self.assertIn("replay time", arm.cost()["measures"],
                      "wall_s must be labelled as replay time, not thinking time")

    @needs_hello
    def test_a_recorded_plan_may_name_an_elf_instead_of_megabytes_of_hex(self):
        arm = RecordedArm("bench/judgment/arms/mind-opus5.json")
        ctx = T.BringUpContext(goal="g", dtb_summary={},
                               elf_path=HELLO_ELF, hello={})
        plan = arm.bring_up(ctx)
        self.assertTrue(plan, "the plan must expand to something")
        self.assertTrue(all(op["op"] in ("poke", "run") for op in plan))
        self.assertTrue(any(op["op"] == "poke" and "hex" in op for op in plan),
                        "the ELF must have been expanded into real pokes")


class TestResultReporting(unittest.TestCase):
    def test_a_score_is_a_fraction_of_the_rubric(self):
        r = T.TaskResult(task="T", arm="a", arm_kind="scripted", ok=False,
                         rubric={"one": True, "two": False})
        self.assertEqual(r.score, "1/2")

    def test_a_rubricless_task_still_reports_something(self):
        self.assertEqual(
            T.TaskResult(task="T", arm="a", arm_kind="scripted", ok=True).score, "1/1")

    def test_results_serialise_for_the_append_only_record(self):
        r = T.TaskResult(task="T", arm="a", arm_kind="scripted", ok=True,
                         rubric={"x": True}, cost={"tokens": 0})
        d = r.to_json()
        self.assertEqual(d["score"], "1/1")
        self.assertEqual(d["arm"], "a")


if __name__ == "__main__":
    unittest.main()
