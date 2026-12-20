"""The operator's ledger, and the three invariants it exists to keep.

`harness/notes.py` is where DESIGN.md §6's disciplines stop being good intentions:

* **Linear ownership** — "at every instant, each non-shareable resource has
  exactly one authoritative owner ... Delegation transfers ownership; nothing
  duplicates it."
* **Irreversibility classes** — a compensable or irreversible channel must have a
  commit path before anything is committed on it.
* **Commit uniqueness** — §15: "Each external channel sequence number is committed
  at most once — across rollback included."

Two of those are also *formal targets* (§15), so the tests are written as the
properties a proof would have to establish, not as coverage of the methods.

The fourth thing under test is §13.7, "assurance dishonesty": `audit()` must go red
on a `proved` with no evidence and on a `judgment` with no stated residual risk. If
that check can never fire, the manifest vocabulary is decoration.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness.notes import (
    Assurance,
    Component,
    Irreversibility,
    Job,
    Ledger,
    LedgerError,
    Reflex,
    check_against_transcript,
)
from harness.transcript.record import Record


class TestLinearOwnership(unittest.TestCase):
    def test_a_resource_cannot_have_two_owners(self):
        """§6, and the whole reason this module is code and not a convention."""
        led = Ledger(machine="t")
        led.declare("hart", "hart1")
        led.claim("hart1", "http")
        with self.assertRaises(LedgerError) as caught:
            led.claim("hart1", "batch")
        self.assertIn("transfers", str(caught.exception),
                      "the message should teach the rule, not just refuse")

    def test_claiming_twice_for_the_same_owner_is_idempotent(self):
        led = Ledger(machine="t")
        led.declare("hart", "hart1")
        led.claim("hart1", "http")
        led.claim("hart1", "http")
        self.assertEqual(led.owner_of("hart1"), "http")

    def test_ownership_transfers_rather_than_duplicating(self):
        led = Ledger(machine="t")
        led.declare("hart", "hart1")
        led.claim("hart1", "http")
        led.transfer("hart1", "batch")
        self.assertEqual(led.owner_of("hart1"), "batch")
        self.assertEqual([r.name for r in led.owned_by("http")], [])
        self.assertEqual([r.name for r in led.owned_by("batch")], ["hart1"])

    def test_release_makes_it_claimable_again(self):
        led = Ledger(machine="t")
        led.declare("hart", "hart1")
        led.claim("hart1", "http")
        led.release("hart1")
        self.assertIsNone(led.owner_of("hart1"))
        led.claim("hart1", "batch")

    def test_an_undeclared_resource_cannot_be_claimed(self):
        """Existence and ownership are different facts, and conflating them is how
        a ledger comes to describe a machine that does not exist."""
        led = Ledger(machine="t")
        for op in (lambda: led.claim("hart9", "x"),
                   lambda: led.transfer("hart9", "x"),
                   lambda: led.release("hart9")):
            with self.assertRaises(LedgerError):
                op()

    def test_audit_catches_duplicated_ownership_in_a_hand_edited_ledger(self):
        """`claim` cannot produce this, but a text editor can."""
        led = Ledger(machine="t")
        led.declare("hart", "hart1")
        led.claim("hart1", "http")
        led.jobs["batch"] = Job(name="batch", harts=[1])
        problems = led.audit()
        self.assertTrue(any("hart1" in p and "batch" in p for p in problems), problems)


class TestIrreversibilityClasses(unittest.TestCase):
    def test_an_irreversible_channel_needs_a_commit_path(self):
        """§6: effects on irreversible channels do not happen by raw poke."""
        led = Ledger(machine="t")
        with self.assertRaises(LedgerError) as caught:
            led.declare_channel("net", Irreversibility.IRREVERSIBLE)
        self.assertIn("§6", str(caught.exception))

    def test_a_revocable_channel_needs_nothing(self):
        led = Ledger(machine="t")
        led.declare_channel("scratch", Irreversibility.REVOCABLE)
        led.declare_channel("disk", Irreversibility.ROLLBACK_SAFE)
        self.assertEqual({name: ch.commit_path for name, ch in led.channels.items()},
                         {"scratch": "none", "disk": "none"})
        self.assertEqual(led.audit(), [])

    def test_a_channel_cannot_be_reclassified(self):
        """Deciding a packet was revocable after all is not a decision available
        to anyone."""
        led = Ledger(machine="t")
        led.declare_channel("net", Irreversibility.IRREVERSIBLE, commit_path="reflex:nic")
        led.declare_channel("net", Irreversibility.IRREVERSIBLE, commit_path="reflex:nic")
        with self.assertRaises(LedgerError):
            led.declare_channel("net", Irreversibility.REVOCABLE)

    def test_the_class_knows_whether_it_needs_discipline(self):
        self.assertTrue(Irreversibility.IRREVERSIBLE.needs_commit_discipline)
        self.assertTrue(Irreversibility.COMPENSABLE.needs_commit_discipline)
        self.assertFalse(Irreversibility.REVOCABLE.needs_commit_discipline)
        self.assertFalse(Irreversibility.ROLLBACK_SAFE.needs_commit_discipline)


class TestCommitUniqueness(unittest.TestCase):
    """§15's third formal target, stated as the property a proof would carry."""

    def setUp(self) -> None:
        self.led = Ledger(machine="t")
        self.led.declare_channel("net", Irreversibility.IRREVERSIBLE,
                                 commit_path="reflex:nic")

    def test_sequence_numbers_are_issued_once_and_in_order(self):
        got = [self.led.commit("net") for _ in range(5)]
        self.assertEqual(got, [0, 1, 2, 3, 4])
        self.assertEqual(len(set(got)), 5)

    def test_committing_on_an_undeclared_channel_is_refused(self):
        with self.assertRaises(LedgerError):
            self.led.commit("nowhere")

    def test_a_number_is_never_reissued_across_a_reload(self):
        """The rollback case, which is the one §10.2 insists on.

        Reloading a ledger is the closest this milestone comes to a Stage-II
        rollback: internal state is restored from notes. The counter must not come
        back with it, because the packets went out.
        """
        for _ in range(3):
            self.led.commit("net")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ledger.json")
            self.led.save(path)
            reloaded = Ledger.load(path)
        self.assertEqual(reloaded.channels["net"].next_seq, 3)
        self.assertEqual(reloaded.commit("net"), 3, "it must continue, not rewind")
        self.assertNotIn(3, self.led.channels["net"].committed)

    def test_audit_catches_a_rewound_counter(self):
        for _ in range(3):
            self.led.commit("net")
        self.led.channels["net"].next_seq = 1  # a hand edit, or a bad rollback
        problems = self.led.audit()
        self.assertTrue(any("rewound" in p for p in problems), problems)

    def test_audit_catches_a_number_committed_twice(self):
        self.led.commit("net")
        self.led.channels["net"].committed.append(0)
        problems = self.led.audit()
        self.assertTrue(any("twice" in p for p in problems), problems)

    def test_every_commit_leaves_a_trace(self):
        self.led.commit("net", what="an ARP reply")
        self.assertTrue(any("commit net#0" in e["text"] for e in self.led.journal))


class TestAssuranceHonesty(unittest.TestCase):
    """§13.7 — "manifests fail to keep operator judgment distinguishable from
    proof". The point of these tests is that the check *can* go red."""

    def test_proved_without_evidence_is_a_problem(self):
        led = Ledger(machine="t")
        led.undertake("mem-safe", "the workload cannot leave its range",
                      Assurance.PROVED)
        problems = led.audit()
        self.assertTrue(any("confidence inflation" in p for p in problems), problems)

    def test_proved_with_evidence_is_accepted(self):
        led = Ledger(machine="t")
        led.undertake("mem-safe", "the workload cannot leave its range",
                      Assurance.PROVED, evidence="certificate sha256:ab...")
        self.assertEqual(led.audit(), [])

    def test_isolation_needs_evidence_and_assumptions(self):
        led = Ledger(machine="t")
        led.undertake("confined", "the workload cannot leave its cell",
                      Assurance.ISOLATED)
        self.assertTrue(any("hardware isolation" in p for p in led.audit()))
        led.undertake(
            "confined",
            "the workload cannot leave its cell",
            Assurance.ISOLATED,
            assumptions=["CPU accesses only; no DMA authority"],
            evidence="transcript seq 4 pmpcell + probe test",
            revision_reason="record the cell installation and its assumptions",
        )
        self.assertEqual(led.audit(), [])

    def test_repeat_is_idempotent_but_changed_commitments_need_a_recorded_reason(self):
        led = Ledger()
        original = led.undertake("task", "done", "proved", evidence="certificate")
        self.assertIs(led.undertake("task", "done", "proved", evidence="certificate"),
                      original)
        for reason in (None, "", " "):
            with self.assertRaises(LedgerError):
                led.undertake("task", "maybe", "judgment", residual_risk="uncertain",
                              revision_reason=reason)
        with self.assertRaises(LedgerError):
            led.undertake("typo", "done", "tested", revision_reason="fix task")
        self.assertEqual(led.obligations, {"task": original})
        self.assertEqual(led.journal, [])
        led.undertake("task", "maybe", "judgment", residual_risk="uncertain",
                      revision_reason="evidence withdrawn")
        back = Ledger.from_json(json.loads(json.dumps(led.to_json())))
        change, = back.journal
        self.assertEqual(change["reason"], "evidence withdrawn")
        self.assertEqual(change["previous"]["evidence"], "certificate")
        self.assertEqual(change["updated"]["assurance"], "judgment")
        self.assertEqual(back.obligations["task"].statement, "maybe")

    def test_judgment_without_a_stated_residual_risk_is_a_problem(self):
        led = Ledger(machine="t")
        led.undertake("looks-fine", "it seemed all right", Assurance.JUDGMENT)
        problems = led.audit()
        self.assertTrue(any("residual risk" in p for p in problems), problems)

    def test_judgment_with_a_stated_risk_is_accepted(self):
        led = Ledger(machine="t")
        led.undertake("looks-fine", "it seemed all right", Assurance.JUDGMENT,
                      residual_risk="it may not be")
        self.assertEqual(led.audit(), [])

    def test_only_proof_and_isolation_count_as_evidence(self):
        self.assertTrue(Assurance.PROVED.is_evidence)
        self.assertTrue(Assurance.ISOLATED.is_evidence)
        for weak in (Assurance.GUARDED, Assurance.TESTED, Assurance.JUDGMENT):
            self.assertFalse(weak.is_evidence, weak)

    def test_the_committed_ledgers_audit_clean(self):
        """The demos write these; a red one means a demo lied."""
        for machine in (
            "m0-puppet",
            "m1-gate",
            "m2-service",
            "m2-exit",
            "m3-checksum",
            "m3-society",
        ):
            path = Path(__file__).resolve().parents[1] / "notes" / machine / "ledger.json"
            with self.subTest(machine=machine):
                self.assertTrue(path.is_file(), path)
                self.assertEqual(Ledger.load(path).audit(), [])


class TestDanglingReferences(unittest.TestCase):
    def test_a_job_naming_an_undeclared_channel_or_obligation(self):
        led = Ledger(machine="t")
        led.jobs["http"] = Job(name="http", channels=["net"], obligations=["latency"])
        problems = led.audit()
        self.assertTrue(any("undeclared channel" in p for p in problems), problems)
        self.assertTrue(any("undeclared obligation" in p for p in problems), problems)

    def test_a_reflex_routed_a_vector_somebody_else_owns(self):
        led = Ledger(machine="t")
        led.declare("vector", "vector:25")
        led.claim("vector:25", "other-reflex")
        led.reflexes["mine"] = Reflex(name="mine", recipe="r", addr=0x8020_0000,
                                      length=8, entry=0x8020_0000, vectors=[25])
        problems = led.audit()
        self.assertTrue(any("vector 25" in p for p in problems), problems)


class TestPmpCellManifest(unittest.TestCase):
    def _ledger(self) -> Ledger:
        led = Ledger(machine="t")
        led.declare("hart", "hart1")
        led.claim("hart1", "checksum")
        led.jobs["checksum"] = Job(
            name="checksum",
            harts=[1],
            regions=[{"addr": 0x8040_0000, "len": 0x1000}],
            entry=0x8040_0000,
            priv="S",
            isolation="pmp-cell",
            isolation_config={
                "hart": 1,
                "base": 0x8040_0000,
                "length": 0x1_0000,
                "setting": 0x8040_0010,
            },
        )
        return led

    def test_one_aligned_cell_and_no_device_audits_clean(self):
        self.assertEqual(self._ledger().audit(), [])

    def test_memory_outside_the_cell_is_rejected(self):
        led = self._ledger()
        led.jobs["checksum"].regions.append({"addr": 0x8050_0000, "len": 8})
        self.assertTrue(any("outside its PMP cell" in p for p in led.audit()))

    def test_a_dma_device_owned_by_the_job_is_rejected(self):
        led = self._ledger()
        led.declare("device", "nic", dma_capable=True)
        led.claim("nic", "checksum")
        self.assertTrue(any("DMA-capable" in p for p in led.audit()))

    def test_setting_hart_privilege_and_alignment_are_checked(self):
        edits = (
            lambda job: job.harts.append(2),
            lambda job: setattr(job, "priv", "M"),
            lambda job: job.isolation_config.update(setting=0x8040_0011),
            lambda job: job.isolation_config.update(base=0x8040_1000),
        )
        for edit in edits:
            led = self._ledger()
            edit(led.jobs["checksum"])
            with self.subTest(job=led.jobs["checksum"]):
                self.assertTrue(any("malformed PMP-cell" in p for p in led.audit()))


class TestInventory(unittest.TestCase):
    def test_an_empty_machine_has_an_empty_inventory(self):
        """§9.7: a machine with zero recipes installed is valid."""
        self.assertEqual(Ledger(machine="bare").inventory(), [])

    def test_the_inventory_names_what_was_installed(self):
        led = Ledger(machine="t")
        led.reflexes["uart-echo"] = Reflex(name="uart-echo", recipe="r", addr=1,
                                          length=1, entry=1)
        led.jobs["http"] = Job(name="http", channels=["net"], isolation="pmp-cell")
        inv = led.inventory()
        self.assertIn("uart-echo", inv)
        self.assertIn("http-wiring", inv)
        self.assertIn("isolation:pmp-cell", inv)

    def test_protocols_and_transports_are_inventory_components(self):
        led = Ledger(machine="t")
        led.components["uart"] = Component(
            name="uart", kind="transport", evidence="transcript backend"
        )
        led.components["ring"] = Component(
            name="ethernet-ring-v1", kind="protocol", evidence="poked ring ranges"
        )
        self.assertEqual(led.inventory(), ["ethernet-ring-v1", "uart"])

    def test_an_unevidenced_component_is_dishonest(self):
        led = Ledger(machine="t")
        led.components["ghost"] = Component(name="ghost", kind="protocol", evidence="")
        self.assertTrue(any("no evidence" in p for p in led.audit()), led.audit())


class TestAgainstTheTranscript(unittest.TestCase):
    """PLAN.md §5 item 4: the notes must be consistent with what actually happened.

    A ledger claiming a reflex the transcript never installed is a mind fooling
    itself, and that is the failure §13.7 predicts.
    """

    def _rec(self, name, args, seq=1):
        return Record(seq=seq, dir="cmd", name=name, args=args)

    def test_a_reflex_nobody_poked_is_caught(self):
        led = Ledger(machine="t")
        led.reflexes["ghost"] = Reflex(name="ghost", recipe="r", addr=0x8020_0000,
                                       length=64, entry=0x8020_0000)
        problems = check_against_transcript(led, [])
        self.assertTrue(any("no poke covering it" in p for p in problems), problems)

    def test_a_reflex_that_was_poked_is_accepted(self):
        led = Ledger(machine="t")
        led.reflexes["real"] = Reflex(name="real", recipe="r", addr=0x8020_0000,
                                      length=64, entry=0x8020_0000)
        recs = [self._rec("poke", {"addr": 0x8020_0000, "data": {"len": 64}})]
        self.assertEqual(check_against_transcript(led, recs), [])

    def test_a_claimed_route_with_no_route_verb_is_caught(self):
        led = Ledger(machine="t")
        led.reflexes["real"] = Reflex(name="real", recipe="r", addr=0x8020_0000,
                                      length=64, entry=0x8020_0000, vectors=[25])
        recs = [self._rec("poke", {"addr": 0x8020_0000, "data": {"len": 64}})]
        problems = check_against_transcript(led, recs)
        self.assertTrue(any("no route for it" in p for p in problems), problems)

    def test_a_job_that_never_ran_is_caught(self):
        led = Ledger(machine="t")
        led.jobs["http"] = Job(name="http", harts=[1], entry=0x8000_0000)
        problems = check_against_transcript(led, [])
        self.assertTrue(any("no matching run" in p for p in problems), problems)

    def test_a_pmp_cell_must_be_installed_before_the_job_runs(self):
        led = Ledger(machine="t")
        led.jobs["checksum"] = Job(
            name="checksum",
            harts=[1],
            entry=0x8040_0000,
            priv="S",
            isolation="pmp-cell",
            isolation_config={"setting": 0x8040_0010},
        )
        run = self._rec(
            "run",
            {"hart": 1, "pc": 0x8040_0000, "regs": {}, "priv": 1},
            seq=2,
        )
        problems = check_against_transcript(led, [run])
        self.assertTrue(any("does not install it before run" in p for p in problems))

        install = self._rec(
            "sysreg",
            {"csr": "pmpcell", "rw": "w", "value": 0x8040_0010, "hart": 1},
            seq=1,
        )
        self.assertEqual(check_against_transcript(led, [install, run]), [])

    def test_a_job_region_nobody_poked_is_caught(self):
        led = Ledger(machine="t")
        led.jobs["http"] = Job(
            name="http",
            regions=[{"paddr": 0x8024_0000, "memsz": 64}],
        )
        problems = check_against_transcript(led, [])
        self.assertTrue(any("no poke covering it" in p for p in problems), problems)

    def test_refused_commands_do_not_count_as_having_happened(self):
        led = Ledger(machine="t")
        led.reflexes["real"] = Reflex(name="real", recipe="r", addr=0x8020_0000,
                                      length=64, entry=0x8020_0000)
        refused = Record(seq=1, dir="cmd", name="poke",
                         args={"addr": 0x8020_0000, "data": {"len": 64}},
                         ok=False, error="gate_range")
        problems = check_against_transcript(led, [refused])
        self.assertTrue(problems, "a refused poke installed nothing")


class TestPersistence(unittest.TestCase):
    def test_a_ledger_round_trips_through_json(self):
        led = Ledger(machine="t", backend="gateport-uart")
        led.declare("hart", "hart1")
        led.claim("hart1", "http")
        led.declare_channel("net", Irreversibility.IRREVERSIBLE, commit_path="reflex:nic")
        led.commit("net")
        led.undertake("x", "y", Assurance.TESTED, assumptions=["a"], evidence="e")
        led.reflexes["r"] = Reflex(name="r", recipe="rr", addr=1, length=2, entry=1,
                                   vectors=[25], assurance=Assurance.ISOLATED)
        led.components["ring"] = Component(
            name="ring", kind="protocol", evidence="transcript seq 4"
        )
        # The job must own the hart it claims, or `audit` will rightly object —
        # which it did, the first time this test was written.
        led.jobs["http"] = Job(name="http", harts=[1])

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "ledger.json")
            led.save(path)
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            back = Ledger.load(path)

        self.assertEqual(raw["channels"]["net"]["irreversibility"], "irreversible")
        self.assertEqual(back.owner_of("hart1"), "http")
        self.assertIs(back.channels["net"].irreversibility, Irreversibility.IRREVERSIBLE)
        self.assertIs(back.obligations["x"].assurance, Assurance.TESTED)
        self.assertIs(back.reflexes["r"].assurance, Assurance.ISOLATED)
        self.assertEqual(back.components["ring"].kind, "protocol")
        self.assertEqual(back.jobs["http"].harts, [1])
        self.assertEqual(back.audit(), [])

    def test_saving_is_atomic_enough_to_survive_being_watched(self):
        """`save` writes a temp file and renames, so a reader never sees half."""
        led = Ledger(machine="t")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ledger.json")
            led.save(path)
            self.assertFalse(os.path.exists(path + ".tmp"))
            led.save(path)  # and it overwrites cleanly
            self.assertTrue(os.path.exists(path))

    def test_failed_sync_preserves_previous_snapshot_and_cleans_private_temp(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "ledger.json"
            other = Path(d) / "ledger.json.tmp"
            other.write_text("other writer")
            Ledger(machine="first").save(path)
            with mock.patch("harness.notes.os.fsync", side_effect=OSError("full")), \
                    self.assertRaisesRegex(OSError, "full"):
                Ledger(machine="second").save(path)
            self.assertEqual(Ledger.load(path).machine, "first")
            self.assertEqual(other.read_text(), "other writer")
            self.assertEqual(set(Path(d).iterdir()), {path, other})

    @unittest.skipUnless(hasattr(os, "O_DIRECTORY"), "POSIX directory sync")
    def test_snapshot_syncs_data_before_publication_then_new_directory_entries(self):
        synced = []
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "new" / "ledger.json"

            def sync(fd):
                synced.append((stat.S_ISDIR(os.fstat(fd).st_mode), path.exists()))

            with mock.patch("harness.notes.os.fsync", side_effect=sync):
                Ledger().save(path)
        self.assertEqual(synced, [(False, False), (True, True), (True, True)])


if __name__ == "__main__":
    unittest.main()
