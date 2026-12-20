"""Trace conformance: recorded gate behaviour replayed through the Lean model.

Three layers, each with a passing control, a counterexample that changes the
verdict, and a case where the evidence is missing:

* `ProjectionTests` — `tools/conformance.py` turning transcripts into traces.
  Pure Python; needs neither Lean nor QEMU.
* `CheckerTests` — the Lean executable `conform` on the committed traces and on
  transcripts tampered with here. Skipped only when `lake` is not installed.
* `LiveGateTests` — a booted gate driven through refusals, rollbacks and local
  transitions, recorded, projected and checked. Needs QEMU and `build/`.

`python3 -m tests.test_conformance record` makes fresh recordings under
`build/`. The committed inputs belong to their original gate revisions.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from harness.become import LOCAL_ACK_MAGIC, LOCAL_BECOME_MAGIC, WorldDescriptor  # noqa: E402
from harness.protocol.schema import Nak, Priv  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.api import VerbError  # noqa: E402
from tools import conformance  # noqa: E402

GATE = REPO / "build" / "gate" / "gate.elf"

#: Scenarios the task names; each must exist as a hand-written trace.
REQUIRED_HANDWRITTEN = (
    "clean-handoff", "rollback", "stale-capability", "replayed-descriptor",
    "double-activate", "ack-wrong-generation", "finalize-before-ack",
)

# -- machine layout for synthetic and live transcripts ------------------------

CELL_A = 0x8040_0000
CELL_B = 0x8041_0000
CELL_SIZE = 0x1_0000
BUILDER_SETTING = CELL_A | 17  # A and B together: the constructor's cell
SHARED_BASE = 0x8180_0000
SHARED_SETTING = SHARED_BASE | 16
IO_SETTING = 0x1000_1000 | 12  # a virtio slot; the gate reserves the other devices
OTHER_CELL = 0x8060_0000  # a second confined hart's cell, for a caller nobody named
SCRATCH = 0x8010_0000
ENTRY, CODE_AREA = 0x100, 32
CAPSULE, CAPSULE_LEN = 0x800, 16
HELLO = {"backend": "test", "boot_hart": 0, "dtb_addr": 0, "dtb_len": 0,
         "gate_len": 0x12000, "gate_start": 0x8000_0000, "gate_ver": 3, "nharts": 4,
         "proto_ver": 2, "tick_us": 100_000}

# `j .`
SPIN = struct.pack("<I", 0x0000_006F)
# `ld t0,0(a0); sd a1,0(t0); j .`: publish the generation where the capsule says.
PUBLISH = struct.pack("<III", 0x0005_3283, 0x00B2_B023, 0x0000_006F)
# `ld t0,0(a0); sd a1,0(t0); ld a7,8(a0); mv a0,a1; ecall; j .`: publish, then
# acknowledge locally with the magic the capsule carries.
PUBLISH_ACK = struct.pack("<IIIIII", 0x0005_3283, 0x00B2_B023, 0x0085_3883,
                          0x0005_8513, 0x0000_0073, 0x0000_006F)
# `ecall; sd a5,0(a4); j .`: the local become; a rollback resumes after it.
BECOME = struct.pack("<III", 0x0000_0073, 0x00F7_3023, 0x0000_006F)


def descriptor(generation: int, base: int = CELL_A, **changes) -> WorldDescriptor:
    values = dict(
        generation=generation, cell=base | 16, pc=base + ENTRY, sp=base + CELL_SIZE,
        capsule_addr=base + CAPSULE, capsule_len=CAPSULE_LEN, cell_hash=bytes(32),
        deadline_us=100_000, hart=2, priv=Priv.S, shared_cell=SHARED_SETTING)
    values.update(changes)
    return WorldDescriptor(**values)


class SyntheticTranscript(Transcript):
    """Assign test times before the writer links and seals a record."""

    def __init__(self, path, spacing_us):
        self.spacing_us = spacing_us
        super().__init__(path, meta={"backend": "test"})

    def _write(self, rec, **kwargs):
        rec.t_wall = 1 + self.seq * self.spacing_us / 1_000_000
        return super()._write(rec, **kwargs)


class Script:
    """Write a synthetic transcript the way `TranscribingRig` would."""

    def __init__(self, folder: str, gate_ver: int | None = 3, spacing_us: int = 200_000) -> None:
        self.path = os.path.join(folder, "transcript.jsonl")
        self.log = SyntheticTranscript(self.path, spacing_us)
        hello = dict(HELLO, gate_ver=gate_ver)
        if gate_ver is None:
            del hello["gate_ver"]
        self.log.cmd("hello", {}, result=hello)

    def ok(self, name: str, args: dict | None = None, result=None) -> "Script":
        self.log.cmd(name, args or {}, result=result)
        return self

    def nak(self, name: str, args: dict, reason: str, detail: int = 0) -> "Script":
        self.log.cmd(name, args, ok=False, error=reason, meta={"detail": detail})
        return self

    def prepare(self, generation: int, capability: int | None = None) -> "Script":
        capability = generation if capability is None else capability
        return self.ok("prepare", {}, {"generation": generation, "capability": capability})

    def activate(self, capability: int, world: WorldDescriptor) -> "Script":
        return self.ok("activate", {"capability": capability, "descriptor": world.to_json()})

    def poke(self, addr: int = SCRATCH, data: bytes = b"\0") -> "Script":
        return self.ok("poke", {"addr": addr, "data": data})

    def done(self) -> str:
        self.log.close()
        return self.path


def kinds(projection: conformance.Projection) -> list[str]:
    return [item.kind for item in projection.events]


class ProjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def script(self, gate_ver: int | None = 3, *, spacing_us: int = 200_000) -> Script:
        return Script(tempfile.mkdtemp(dir=self.folder), gate_ver, spacing_us)

    def test_record_never_reuses_an_existing_transcript(self):
        path = Path(self.script().prepare(1).done())
        prior = path.read_bytes()
        with self.assertRaises(FileExistsError):
            record("grant-port", path.parent)
        self.assertEqual(path.read_bytes(), prior)

    # -- controls ----------------------------------------------------------

    def test_a_handoff_on_the_port_needs_no_inference(self):
        path = (self.script().prepare(1).poke().activate(1, descriptor(1))
                .ok("ack", {"generation": 1}).ok("finalize", {"generation": 1}).done())
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined")
        self.assertEqual(kinds(projection),
                         ["boot", "prepare", "mutate", "activate", "ack", "finalize"])
        self.assertEqual(projection.inferred, {"boot": 1},
                         "only the boot state is assumed; every step was a port command")
        self.assertIn("gate=ok issued_generation=1 issued_capability=1", projection.trace)

    def test_a_transcript_without_transition_verbs_says_so(self):
        projection = conformance.project(self.script().poke().poke().done())
        self.assertEqual(projection.status, "no-transitions")
        self.assertIsNone(projection.trace)

    # -- inference, and that it is marked ------------------------------------

    def test_a_rollback_is_inferred_from_the_next_accepted_prepare(self):
        path = (self.script().prepare(1).activate(1, descriptor(1))
                .nak("poke", {"addr": SCRATCH, "data": b"\0"}, "bad_state", 2)
                .prepare(2).done())
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined")
        self.assertEqual(kinds(projection),
                         ["boot", "prepare", "activate", "mutate", "deadline", "timeout", "prepare"])
        hidden = [item for item in projection.events if item.kind in ("deadline", "timeout")]
        self.assertTrue(all(item.inferred for item in hidden))
        self.assertTrue(all(dict(item.fields)["via"] == "prepare-accepted" for item in hidden))
        self.assertEqual(projection.inferred, {"boot": 1, "deadline": 1, "timeout": 1})
        self.assertEqual(len(projection.rollback_timing), 1)

    def test_a_local_acknowledgement_is_inferred_from_an_accepted_finalize(self):
        world = descriptor(1, io_cell=IO_SETTING)
        path = self.script().prepare(1).activate(1, world).ok("finalize", {"generation": 1}).done()
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined")
        ack = next(item for item in projection.events if item.kind == "ack")
        self.assertTrue(ack.inferred)
        self.assertEqual(dict(ack.fields)["caller"], "hart:2",
                         "the acknowledging hart is the descriptor's, which is on the wire")

    def test_a_late_ack_refused_in_phase_two_infers_only_the_deadline(self):
        path = (self.script().prepare(1).activate(1, descriptor(1))
                .nak("ack", {"generation": 1}, "bad_state", 2).done())
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined")
        self.assertEqual(kinds(projection), ["boot", "prepare", "activate", "deadline", "ack"])
        self.assertNotIn("timeout", projection.inferred)

    def test_a_hash_mismatch_drops_the_prepared_identity(self):
        path = (self.script().prepare(1)
                .nak("activate", {"capability": 1, "descriptor": descriptor(1).to_json()},
                     "hash_mismatch", 7)
                .nak("activate", {"capability": 1, "descriptor": descriptor(1).to_json()},
                     "bad_state", 0).done())
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined")
        self.assertEqual(kinds(projection), ["boot", "prepare", "activate", "abandon", "activate"])
        self.assertIn("pages_match=0", projection.events[2].render())

    def test_two_explanations_are_kept_until_a_reply_decides(self):
        world = descriptor(1, io_cell=IO_SETTING)
        installed = {"csr": "pmpio", "rw": "r", "value": None, "hart": 2}
        start = self.script().prepare(1).activate(1, world).ok("sysreg", installed, IO_SETTING)
        start.poke()  # only a rolled-back gate accepts this
        projection = conformance.project(start.done())
        self.assertEqual(projection.status, "determined")
        self.assertEqual(projection.branches, 1)
        self.assertEqual(kinds(projection)[3:], ["deadline", "timeout", "observe", "mutate"])

    def test_no_io_after_a_rollback_is_not_read_as_a_provisional_world(self):
        # The predecessor held no I/O, so its hart reads zero again once it is back.
        world = descriptor(1, io_cell=IO_SETTING)
        reading = {"csr": "pmpio", "rw": "r", "value": None, "hart": 2}
        path = (self.script().prepare(1).activate(1, world).ok("sysreg", reading, 0)
                .prepare(2).ok("sysreg", reading, 0).done())
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertEqual(kinds(projection),
                         ["boot", "prepare", "activate", "observe", "deadline", "timeout",
                          "prepare"],
                         "the second zero is no evidence about the model's effect authority")
        self.assertEqual(projection.used["sysreg:pmpio"], 1,
                         "with no candidate outstanding the reading is not used at all")


    def test_structural_facts_come_from_the_descriptor(self):
        cases = {
            "deadline_bounded": descriptor(1, deadline_us=999),
            "lower_privilege": replace(descriptor(1), priv=3),
            "entries_legal": descriptor(1, pc=CELL_A + ENTRY + 2),
            "gate_untouched": descriptor(1, shared_cell=0x8000_0000 | 16),
            "ownership_exclusive": descriptor(1, shared_cell=CELL_A | 16),
        }
        for fact, world in cases.items():
            with self.subTest(fact=fact):
                value = world.to_json()
                value["priv"] = int(value["priv"])
                facts, attested = conformance.candidate_facts(value, HELLO, False, local=False)
                self.assertFalse(facts[fact])
                self.assertNotIn(fact, attested)
        facts, attested = conformance.candidate_facts(descriptor(1).to_json(), HELLO, True,
                                                      local=False)
        self.assertFalse(facts["routes_absent"])
        self.assertEqual(attested, ["pages_match"])

    def test_an_accepted_activation_with_a_live_direct_route_is_not_whitewashed(self):
        route = {"vec": 9, "target": {"kind": "direct", "pc": CELL_A, "priv": 1}}
        path = self.script().ok("route", route).prepare(1).activate(1, descriptor(1)).done()
        projection = conformance.project(path)
        self.assertIn("routes_absent=0", projection.trace,
                      "the fact is computed from the route record, not from the acceptance")

    # -- missing evidence must not score as success --------------------------

    def assertUndetermined(self, path: str, fragment: str, **options) -> None:
        projection = conformance.project(path, **options)
        self.assertEqual(projection.status, "undetermined", projection.report())
        self.assertIsNone(projection.trace)
        self.assertTrue(any(fragment in reason for reason in projection.reasons),
                        projection.reasons)

    def test_an_unsettled_ending_is_undetermined(self):
        world = descriptor(1, io_cell=IO_SETTING)
        installed = {"csr": "pmpio", "rw": "r", "value": None, "hart": 2}
        path = self.script().prepare(1).activate(1, world).ok("sysreg", installed, IO_SETTING).done()
        self.assertUndetermined(path, "2 different hidden-event sequences")

    def test_early_opening_cannot_be_explained_as_a_compatible_rollback(self):
        for evidence in ("poke", "prepare", "phase"):
            with self.subTest(evidence=evidence):
                script = self.script(gate_ver=5, spacing_us=36).prepare(1).activate(
                    1, descriptor(1, deadline_us=5_000_000))
                if evidence == "poke":
                    script.poke()
                elif evidence == "prepare":
                    script.prepare(2)
                else:
                    script.ok("sysreg", {"csr": "phase", "rw": "r", "hart": 0}, 0)
                self.assertUndetermined(script.done(), "after only 36 us")

    def test_revision_five_rejects_mmio_in_both_ram_roles(self):
        for candidate in (descriptor(1, base=0x1001_0000),
                          descriptor(1, shared_cell=IO_SETTING),
                          descriptor(1, io_cell=0x0C20_5000 | 12)):
            facts, _ = conformance.candidate_facts(
                candidate.to_json(), dict(HELLO, gate_ver=5), False, local=False)
            self.assertFalse(facts["entries_legal"])

    def test_an_unreadable_record_is_undetermined(self):
        path = self.script().prepare(1).activate(1, descriptor(1)).prepare(2).done()
        lines = Path(path).read_bytes().splitlines(keepends=True)
        lines[2] = b"{\n"
        Path(path).write_bytes(b"".join(lines))
        self.assertUndetermined(path, "unreadable")

    def test_a_missing_record_is_undetermined(self):
        path = self.script().prepare(1).activate(1, descriptor(1)).prepare(2).done()
        lines = Path(path).read_bytes().splitlines(keepends=True)
        del lines[3]
        Path(path).write_bytes(b"".join(lines))
        self.assertUndetermined(path, "sequence numbers jump")

    def test_missing_seal_or_final_complete_record_is_undetermined(self):
        for damage in ("seal", "last command"):
            with self.subTest(damage=damage):
                path = Path(self.script(5).prepare(1).activate(1, descriptor(1)).done())
                self.assertEqual(conformance.project(path).status, "determined")
                if damage == "seal":
                    path.with_suffix(".jsonl.seal").unlink()
                else:
                    path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[:-1]))
                self.assertUndetermined(path, "unverified ending")

    def test_a_verb_the_rig_lost_is_undetermined(self):
        script = self.script().prepare(1)
        script.log.cmd("activate", {"capability": 1, "descriptor": descriptor(1).to_json()},
                       ok=False, error="rig-closed", meta={"message": "gone"})
        self.assertUndetermined(script.done(), "whether the gate executed it is unknown")

    def test_a_busy_activation_is_undetermined(self):
        path = (self.script().prepare(1)
                .nak("activate", {"capability": 1, "descriptor": descriptor(1).to_json()},
                     "busy", 2).done())
        self.assertUndetermined(path, "does not say whether the transition state changed")

    def test_a_busy_prepare_changes_nothing_and_is_kept_in_the_trace(self):
        path = self.script().nak("prepare", {}, "busy", 0).prepare(1).done()
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined")
        self.assertIn("prepare constructor=none gate=refused reason=busy", projection.trace)

    def test_an_unexplained_bad_args_is_undetermined(self):
        path = (self.script().prepare(1)
                .nak("activate", {"capability": 1, "descriptor": descriptor(1).to_json()},
                     "bad_args", 2).done())
        self.assertUndetermined(path, "every structural fact the transcript settles holds")

    def test_a_resumed_transcript_is_undetermined(self):
        path = self.script().prepare(1).done()
        with Transcript(path, meta={"backend": "test"}) as log:
            log.cmd("prepare", {}, result={"generation": 2, "capability": 2})
        self.assertUndetermined(path, "resumed")

    # -- local become --------------------------------------------------------

    def local_become(self, script: Script) -> Script:
        world = descriptor(1)
        launch = {"hart": 1, "pc": CELL_B, "priv": 1,
                  "regs": {"a0": 1, "a1": CELL_B + 0x1000, "a2": 112, "a7": LOCAL_BECOME_MAGIC}}
        return (script.prepare(1).poke(CELL_B + 0x1000, world.encode()).ok("run", launch))

    def test_a_local_become_is_inferred_and_its_grant_is_marked_assumed(self):
        script = self.local_become(self.script())
        path = script.ok("ack", {"generation": 1}).ok("finalize", {"generation": 1}).done()
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined", projection.report())
        prepare = next(item for item in projection.events if item.kind == "prepare")
        self.assertEqual(dict(prepare.fields)["constructor"], 1)
        self.assertEqual(dict(prepare.fields)["assumed"], "constructor")
        activate = next(item for item in projection.events if item.kind == "activate")
        self.assertTrue(activate.inferred)
        self.assertEqual(dict(activate.fields)["caller"], "hart:1")
        self.assertIn("ownership_exclusive", dict(activate.fields)["attested"])
        self.assertTrue(any("predates the constructor argument" in text
                            for text in projection.assumptions))

    def test_a_local_become_without_its_descriptor_is_undetermined(self):
        launch = {"hart": 1, "pc": CELL_B, "priv": 1,
                  "regs": {"a0": 1, "a1": CELL_B + 0x1000, "a2": 112, "a7": LOCAL_BECOME_MAGIC}}
        path = self.script().prepare(1).ok("run", launch).ok("ack", {"generation": 1}).done()
        self.assertUndetermined(path, "descriptor it presented is not in the transcript")

    def test_a_refused_local_become_is_undetermined(self):
        script = self.local_become(self.script())
        script.log.event("trap", {"hart": 1, "cause": 9, "epc": CELL_B})
        self.assertUndetermined(script.prepare(2).done(), "its local become was refused")

    # -- constructor grants and refusal numbers ------------------------------

    def granted(self, world: WorldDescriptor | None = None,
                lifetime_us: int = 30_000_000) -> Script:
        """Hart 1 is confined, named in `prepare`, and has a descriptor staged."""
        cell = {"csr": "pmpcell", "rw": "w", "value": BUILDER_SETTING, "hart": 1}
        script = self.script(gate_ver=4).ok("sysreg", cell, BUILDER_SETTING)
        script.ok("prepare", {"constructor": 1, "lifetime_us": lifetime_us},
                  {"generation": 1, "capability": 1})
        if world is not None:
            script.poke(CELL_B + 0x1000, world.encode())
        return script

    @staticmethod
    def frozen(script: Script, hart: int, reason: int, capability: int = 1) -> Script:
        """The trap event of a hart refused at its PXBECOME ecall."""
        x = [0] * 32
        x[10], x[11], x[12], x[17] = capability, CELL_B + 0x1000, 112, LOCAL_BECOME_MAGIC
        script.log.event("trap", {"hart": hart, "cause": 9, "epc": CELL_B, "tval": reason,
                                  "snapshot": {"x": x}})
        return script

    @staticmethod
    def refusals(projection: conformance.Projection) -> list[tuple[str, str]]:
        return [(dict(item.fields)["caller"], dict(item.fields)["reason"])
                for item in projection.events
                if item.kind == "activate" and dict(item.fields)["gate"] == "refused"]

    def test_the_constructor_argument_is_used_and_nothing_is_assumed(self):
        launch = {"hart": 1, "pc": CELL_B, "priv": 1,
                  "regs": {"a0": 1, "a1": CELL_B + 0x1000, "a2": 112, "a7": LOCAL_BECOME_MAGIC}}
        path = (self.granted(descriptor(1)).ok("run", launch)
                .ok("ack", {"generation": 1}).ok("finalize", {"generation": 1}).done())
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined", projection.report())
        prepare = next(item for item in projection.events if item.kind == "prepare")
        self.assertEqual(dict(prepare.fields)["constructor"], 1)
        self.assertNotIn("assumed", dict(prepare.fields))
        self.assertFalse(any("predates" in text for text in projection.assumptions))
        self.assertEqual(projection.inferred, {"boot": 1, "activate": 1})

    def test_the_gate_version_decides_how_an_unnamed_launch_is_read(self):
        # One wire shape, two contracts: a prepare with no constructor, then a
        # hart launched with the PXBECOME arguments, then an accepted port ack.
        def recording(gate_ver):
            self.folder = tempfile.mkdtemp(dir=self.folder)
            return self.local_become(self.script(gate_ver)).ok("ack", {"generation": 1}).done()

        old = conformance.project(recording(3))
        self.assertEqual(old.status, "determined", old.report())
        self.assertIn("prepare constructor=1", old.trace)
        self.assertEqual(old.inferred.get("activate"), 1, "hart 1 was let in")
        self.assertIn("not enforced: the hello at seq 1 reports gate version 3", old.rules[0])
        self.assertIn("# Grant rule: not enforced", old.trace)

        # From version 4 nobody was named, so no hart can have activated: the
        # accepted ack has no explanation and the checker will say so.
        new = conformance.project(recording(4))
        self.assertIn("enforced: the hello at seq 1 reports gate version 4", new.rules[0])
        self.assertIn("prepare constructor=none", new.trace)
        self.assertNotIn("activate", kinds(new))
        self.assertFalse(any("predates" in text for text in new.assumptions))

    def test_without_a_gate_version_the_recording_decides_and_says_so(self):
        plain = conformance.project(
            self.local_become(self.script(None)).ok("ack", {"generation": 1}).done())
        self.assertIn("does not report a gate version, so the recording's contents decide",
                      plain.rules[0])
        self.assertTrue(plain.rules[0].startswith("not enforced"))
        self.assertIn("prepare constructor=1", plain.trace)

        self.folder = tempfile.mkdtemp(dir=self.folder)
        script = self.local_become(self.script(None))
        shown = conformance.project(
            self.frozen(script, 1, 16).activate(1, descriptor(1)).done())
        self.assertEqual(shown.status, "determined", shown.report())
        self.assertTrue(shown.rules[0].startswith("enforced"))
        self.assertIn("reports a refusal number", shown.rules[0])
        self.assertIn("prepare constructor=none", shown.trace)
        self.assertEqual(self.refusals(shown), [("hart:1", "unauthorized")])

    def test_a_recording_with_no_hello_states_the_fallback_and_is_not_a_success(self):
        path = os.path.join(self.folder, "transcript.jsonl")
        log = Transcript(path, meta={"backend": "test"})
        log.cmd("prepare", {}, result={"generation": 1, "capability": 1})
        log.close()
        projection = conformance.project(path)
        self.assertEqual(projection.status, "undetermined", projection.report())
        self.assertIsNone(projection.trace)
        self.assertEqual(len(projection.rules), 1)
        self.assertIn("the recording has no hello, so nothing reports a gate version",
                      projection.rules[0])
        self.assertIn("grant rule: not enforced", projection.report())

    def test_a_version_that_contradicts_the_recording_is_undetermined(self):
        # Version 3 never sent a refusal number. A build that did, while still
        # saying 3, is not one whose contract the recording can vouch for.
        script = self.local_become(self.script(3))
        self.assertUndetermined(self.frozen(script, 1, 16).done(),
                                "which contract the gate enforced is not determined")

    def test_an_unnamed_hart_is_refused_and_the_named_one_loses_nothing(self):
        path = self.frozen(self.granted(descriptor(1)), 3, 16).prepare(2).done()
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertEqual(self.refusals(projection), [("hart:3", "unauthorized")])
        self.assertEqual(projection.inferred, {"boot": 1}, "the refusal is on the wire")

    def test_a_stale_refusal_with_the_right_numbers_means_the_grant_ran_out(self):
        script = self.frozen(self.granted(descriptor(1), lifetime_us=1_000), 1, 15)
        projection = conformance.project(script.activate(1, descriptor(1)).done())
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertEqual(kinds(projection)[-3:], ["grant_expire", "activate", "activate"])
        self.assertTrue(projection.events[-3].inferred)
        self.assertEqual(projection.inferred, {"boot": 1, "grant_expire": 1})
        self.assertEqual(len(projection.expiry_timing), 1)

    def test_a_stale_refusal_for_a_wrong_capability_infers_no_expiry(self):
        path = self.frozen(self.granted(descriptor(1)), 1, 15, capability=9).done()
        projection = conformance.project(path)
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertEqual(projection.inferred, {"boot": 1})
        self.assertEqual(self.refusals(projection), [("hart:1", "stale")])

    def test_a_changed_world_makes_the_named_hart_a_displaced_caller(self):
        shared = {"csr": "pmpshared", "rw": "w", "value": SHARED_SETTING, "hart": 1}
        script = self.granted(descriptor(1)).ok("sysreg", shared, SHARED_SETTING)
        projection = conformance.project(self.frozen(script, 1, 16).done())
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertEqual(self.refusals(projection), [("hart:1:displaced", "unauthorized")])
        self.assertNotIn("world", dict(projection.events[-1].fields).get("attested", ""),
                         "both values are in the transcript, so the change is computed")

    def test_bad_args_is_settled_only_by_a_fact_the_transcript_holds(self):
        # The descriptor names the caller's own hart: `validate` refuses that
        # before anything is captured, so the identity survives.
        own = conformance.project(
            self.frozen(self.granted(descriptor(1, hart=1)), 1, 4).done())
        self.assertEqual(own.status, "determined", own.report())
        self.assertIn("entries_legal=0", own.trace)
        # Nothing the transcript holds explains this one.
        path = self.frozen(self.granted(descriptor(1)), 1, 4).done()
        self.assertUndetermined(path, "whether the prepared identity survived")

    def test_a_busy_or_faulting_become_is_undetermined(self):
        for number in (11, 12):
            with self.subTest(tval=number):
                path = self.frozen(self.granted(descriptor(1)), 1, number).done()
                self.assertUndetermined(path, "does not say whether the transition state")

    def test_a_hash_mismatch_become_spends_the_identity_and_the_grant(self):
        script = self.frozen(self.granted(descriptor(1)), 1, 14)
        projection = conformance.project(self.frozen(script, 1, 16).done())
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertEqual(kinds(projection)[-3:], ["activate", "abandon", "activate"])
        self.assertEqual(self.refusals(projection),
                         [("hart:1", "hash_mismatch"), ("hart:1", "unauthorized")])

    def test_a_refusal_without_its_descriptor_tells_the_phase_or_nothing(self):
        # Authority is checked before the caller's memory is read, so this
        # refusal changed nothing whatever the descriptor said.
        projection = conformance.project(self.frozen(self.granted(), 3, 16).prepare(2).done())
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertEqual(projection.unprojected, 1)
        self.assertEqual(self.refusals(projection), [])
        self.assertUndetermined(self.frozen(self.granted(), 1, 4).done(),
                                "descriptor it presented is not in the transcript")

    def test_a_refused_local_acknowledgement_is_projected_and_changes_nothing(self):
        x = [0] * 32
        x[10], x[17] = 9, LOCAL_ACK_MAGIC
        script = self.script(gate_ver=4).prepare(1).activate(1, descriptor(1))
        script.log.event("trap", {"hart": 2, "cause": 8, "epc": CELL_A + ENTRY, "tval": 15,
                                  "snapshot": {"x": x}})
        projection = conformance.project(script.ok("ack", {"generation": 1}).done())
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertIn("ack caller=hart:2 generation=9 gate=refused reason=stale", projection.trace)
        self.assertEqual(kinds(projection)[-2:], ["ack", "ack"])

    def test_a_recording_that_lost_frames_is_undetermined(self):
        # A refused local call is on the wire only as a trap event. If the
        # gate abandoned a frame, that event may be the one that is missing.
        drops = {"csr": "portdrops", "rw": "r", "value": None, "hart": 0}
        whole = self.granted(descriptor(1)).ok("sysreg", drops, 0).prepare(2).done()
        self.assertEqual(conformance.project(whole).status, "determined")
        self.folder = tempfile.mkdtemp(dir=self.folder)
        lossy = self.granted(descriptor(1)).ok("sysreg", drops, 2).prepare(2).done()
        self.assertUndetermined(lossy, "a reply or a trap event may be missing")

    def test_a_refused_nomination_is_marked_inadmissible_from_the_wire(self):
        script = self.script(gate_ver=4)
        script.nak("prepare", {"constructor": 7, "lifetime_us": 30_000_000}, "bad_args", 7)
        script.nak("prepare", {"constructor": 3, "lifetime_us": 30_000_000}, "bad_args", 3)
        projection = conformance.project(script.prepare(1).done())
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertIn("prepare constructor=7 admissible=0 gate=refused", projection.trace)
        self.assertIn("prepare constructor=3 admissible=0 gate=refused", projection.trace,
                      "hart 3 has no cell since boot")
        self.assertNotIn("attested=admissible", projection.trace)

    # -- published generations -----------------------------------------------

    def test_a_published_generation_is_compared_and_marked_assumed(self):
        word = {"addr": SHARED_BASE, "length": 8}
        path = (self.script().prepare(1).activate(1, descriptor(1))
                .ok("peek", word, struct.pack("<Q", 1)).done())
        projection = conformance.project(path, publish=(SHARED_BASE, 0))
        observed = projection.events[-1]
        self.assertEqual((observed.kind, dict(observed.fields)["authority"]), ("observe", 1))
        self.assertEqual(dict(observed.fields)["assumed"], "authority")

    def test_a_generation_published_before_a_rollback_is_not_compared_after_it(self):
        word = {"addr": SHARED_BASE, "length": 8}
        path = (self.script().prepare(1).activate(1, descriptor(1)).prepare(2)
                .ok("peek", word, struct.pack("<Q", 1)).done())
        projection = conformance.project(path, publish=(SHARED_BASE, 0))
        self.assertEqual(projection.stale_publications, 1)
        self.assertNotIn("observe", kinds(projection))


def lean_summary(text: str) -> dict[str, int]:
    """The counters of an AGREE report, without its final-state line."""
    counted = [line for line in text.splitlines() if "final model state" not in line]
    return {key: int(value)
            for key, value in re.findall(r"(\w+)=(\d+)\b", "\n".join(counted))}


@unittest.skipUnless(shutil.which("lake"),
                     "lake is not installed; the Lean conformance checker cannot be built")
class CheckerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.checker = conformance.build_checker()
        cls._folder = tempfile.TemporaryDirectory()
        cls.folder = cls._folder.name

    @classmethod
    def tearDownClass(cls) -> None:
        cls._folder.cleanup()

    def check_text(self, text: str) -> conformance.Verdict:
        with tempfile.NamedTemporaryFile("w", suffix=".trace", dir=self.folder,
                                         delete=False) as handle:
            handle.write(text)
        return conformance.check(handle.name, self.checker)

    def check_transcript(self, path: str, **options) -> conformance.Verdict:
        projection = conformance.project(path, **options)
        self.assertEqual(projection.status, "determined", projection.report())
        return self.check_text(projection.trace)

    def script(self, gate_ver: int | None = 3, *, spacing_us: int = 200_000) -> Script:
        return Script(tempfile.mkdtemp(dir=self.folder), gate_ver, spacing_us)

    def test_port_ownership_is_never_computed_from_a_valid_descriptor_alone(self):
        for version, evidence in ((4, "assumed=ownership_exclusive"),
                                  (5, "attested=pages_match,ownership_exclusive")):
            with self.subTest(version=version):
                path = self.script(version).prepare(1).activate(1, descriptor(1)).done()
                projection = conformance.project(path)
                self.assertIn(evidence, projection.trace)
                verdict = self.check_text(projection.trace)
                self.assertTrue(verdict.agrees, verdict.text)
                self.assertIn("computed=5", verdict.text)
                self.assertIn(f"assumed_facts={int(version == 4)}", verdict.text)
                self.assertIn(f"gate_attested={1 + int(version == 5)}", verdict.text)

    def test_direct_rollback_authority_needs_no_publication_assumption(self):
        for authority in (0, 1):
            with self.subTest(reported=authority):
                path = (self.script(5).prepare(1).activate(1, descriptor(1))
                        .ok("sysreg", {"csr": 0x7C4, "rw": "r", "hart": 0}, 0)
                        .ok("sysreg", {"csr": 0x7C5, "rw": "r", "hart": 0}, authority)
                        .done())
                projected = conformance.project(path)
                self.assertNotIn("assumed=authority", projected.trace)
                verdict = self.check_text(projected.trace)
                self.assertEqual(verdict.status,
                                 conformance.DISAGREE if authority else conformance.AGREE)

    def test_a_stale_capability_does_not_attest_an_unread_image(self):
        path = self.script(5).prepare(1).nak(
            "activate", {"capability": 2, "descriptor": descriptor(1).to_json()},
            "stale", 2).done()
        projection = conformance.project(path)
        self.assertIn("assumed=pages_match,ownership_exclusive", projection.trace)
        verdict = self.check_text(projection.trace)
        self.assertTrue(verdict.agrees, verdict.text)
        self.assertIn("computed=5 gate_attested=0 assumed_facts=2", verdict.text)

    def test_direct_phase_evidence_exposes_an_unfenced_mutation_at_any_time(self):
        for delay in (36, 6_000_000):
            for evidence in ("phase", "refusal"):
                with self.subTest(delay=delay, evidence=evidence):
                    run = self.script(5, spacing_us=delay).prepare(1).activate(1, descriptor(1)).poke()
                    if evidence == "phase":
                        run.ok("sysreg", {"csr": 0x7C4, "rw": "r", "hart": 0}, 2)
                    else:
                        run.nak("park", {"hart": 1}, "bad_state", 2)
                    projected = conformance.project(run.done())
                    self.assertEqual(projected.status, "determined", projected.report())
                    self.assertNotIn("timeout", kinds(projected))
                    verdict = self.check_text(projected.trace)
                    self.assertEqual(verdict.status, conformance.DISAGREE, verdict.text)
                    self.assertIn("gate accepted", verdict.text)

    def test_a_new_preparation_can_explain_another_provisional_phase(self):
        path = (self.script(5).prepare(1).activate(1, descriptor(1)).poke()
                .prepare(2).activate(2, descriptor(2))
                .ok("sysreg", {"csr": "phase", "rw": "r", "hart": 0}, 2)
                .done())
        projected = conformance.project(path)
        self.assertIn("timeout", kinds(projected))
        verdict = self.check_text(projected.trace)
        self.assertTrue(verdict.agrees, verdict.text)

    def test_a_fact_cannot_be_counted_as_both_attested_and_assumed(self):
        path = self.script(5).prepare(1).activate(1, descriptor(1)).done()
        trace = conformance.project(path).trace
        verdict = self.check_text(trace.replace("attested=pages_match",
                                                "assumed=pages_match attested=pages_match"))
        self.assertEqual(verdict.status, conformance.MALFORMED)

    # -- the committed hand-written traces -----------------------------------

    def test_handwritten_traces_are_accepted_or_rejected_as_named(self):
        traces = conformance.handwritten()
        names = {path.stem for path, _ in traces}
        for scenario in REQUIRED_HANDWRITTEN:
            self.assertIn(scenario, names)
        self.assertGreaterEqual(sum(1 for _, want in traces if want), 2,
                                "at least two deliberately inconsistent traces")
        for path, want in traces:
            with self.subTest(trace=path.name):
                verdict = conformance.check(path, self.checker)
                self.assertEqual(verdict.status, want, verdict.text)

    def test_a_rejection_names_the_first_disagreeing_event(self):
        expected = {
            "reject-commit-while-provisional": (7, "gate accepted; the model refuses"),
            "reject-authority-unchanged-on-finalize":
                (8, "gate authority is generation 0; model authority is generation 1"),
            "reject-capability-reissued": (9, "gate issued generation 1; the model issues 2"),
            "reject-early-rollback": (7, "the model has no such step here"),
            "reject-wrong-refusal-reason": (5, "the model state calls for bad_state"),
            "reject-displaced-hart-activates":
                (6, "it would freeze the caller with unauthorized"),
            "reject-expired-grant-activates": (7, "it would freeze the caller with stale"),
            "reject-unnamed-hart-told-stale": (7, "the model state calls for unauthorized"),
            "reject-grant-survives-rollback": (9, "the model state calls for unauthorized"),
            "reject-inadmissible-nomination-accepted":
                (5, "fails its own argument checks"),
        }
        for name, (line, message) in expected.items():
            with self.subTest(trace=name):
                path = conformance.TRACES / "handwritten" / f"{name}.trace"
                verdict = conformance.check(path, self.checker)
                self.assertEqual(verdict.status, conformance.DISAGREE)
                self.assertIn(f"{name}.trace:{line}: ", verdict.text)
                self.assertIn(message, verdict.text)
                self.assertIn("model before:", verdict.text)

    def test_what_is_compared_is_counted(self):
        verdict = conformance.check(
            conformance.TRACES / "handwritten" / "clean-handoff.trace", self.checker)
        summary = lean_summary(verdict.text)
        self.assertEqual(summary["issued_numbers"], 4)
        self.assertEqual(summary["phases"], 6)
        self.assertEqual(summary["refusal_details"], 2)
        self.assertEqual(summary["inferred"], 0)

    # -- malformed and inconclusive traces are not agreement -----------------

    def test_malformed_traces_are_not_agreement(self):
        boot = "positron-trace 1\nboot src=observed\n"
        cases = {
            "no header": "boot src=observed\n",
            "no boot": "positron-trace 1\nprepare constructor=none gate=refused src=observed\n",
            "unknown field": boot + "finalize generation=1 gate=ok colour=red src=observed\n",
            "unknown event": boot + "become src=observed\n",
            "no source": boot + "finalize generation=1 gate=refused\n",
            "prepare without numbers": boot + "prepare constructor=none gate=ok src=observed\n",
            "empty": "",
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.check_text(text).status, conformance.MALFORMED)

    def test_io_withheld_after_acknowledgement_is_reported(self):
        world = descriptor(1, io_cell=IO_SETTING)
        reading = {"csr": "pmpio", "rw": "r", "value": None, "hart": 2}

        def recording(after_ack: int) -> str:
            return (self.script().prepare(1).activate(1, world).ok("sysreg", reading, 0)
                    .ok("sysreg", reading, IO_SETTING)
                    .nak("ack", {"generation": 1}, "bad_state", 3)
                    .ok("sysreg", reading, after_ack).done())

        self.assertTrue(self.check_transcript(recording(IO_SETTING)).agrees)
        verdict = self.check_transcript(recording(0))
        self.assertEqual(verdict.status, conformance.DISAGREE, verdict.text)
        self.assertIn("effect", verdict.text)

    # -- constructor grants ---------------------------------------------------

    granted, frozen = ProjectionTests.granted, staticmethod(ProjectionTests.frozen)

    def test_refused_local_becomes_agree_and_a_wrong_number_does_not(self):
        def recording(unnamed: int, named: int) -> str:
            script = self.frozen(self.granted(descriptor(1), lifetime_us=1_000), 3, unnamed)
            return self.frozen(script, 1, named).activate(1, descriptor(1)).done()

        verdict = self.check_transcript(recording(16, 15))
        self.assertTrue(verdict.agrees, verdict.text)
        self.assertEqual(lean_summary(verdict.text)["refusal_reasons"], 2)
        # Hart 3 was never named: STALE is the answer for an expired grant.
        verdict = self.check_transcript(recording(15, 15))
        self.assertEqual(verdict.status, conformance.DISAGREE, verdict.text)
        self.assertIn("calls for unauthorized", verdict.text)

    def test_a_named_hart_in_its_own_world_told_unauthorized_is_reported(self):
        path = self.frozen(self.granted(descriptor(1)), 1, 16).done()
        verdict = self.check_transcript(path)
        self.assertEqual(verdict.status, conformance.DISAGREE, verdict.text)
        self.assertIn("gate refused (unauthorized); the model accepts", verdict.text)

    def test_a_confined_nomination_refused_is_reported(self):
        cell = {"csr": "pmpcell", "rw": "w", "value": BUILDER_SETTING, "hart": 1}
        path = (self.script(gate_ver=4).ok("sysreg", cell, BUILDER_SETTING)
                .nak("prepare", {"constructor": 1, "lifetime_us": 30_000_000}, "bad_args", 1)
                .done())
        verdict = self.check_transcript(path)
        self.assertEqual(verdict.status, conformance.DISAGREE, verdict.text)
        self.assertIn("gate refused (bad_args); the model accepts", verdict.text)

    def test_an_activation_after_a_spent_grant_is_reported(self):
        script = self.frozen(self.granted(descriptor(1)), 1, 14)
        verdict = self.check_transcript(script.activate(1, descriptor(1)).done())
        self.assertEqual(verdict.status, conformance.DISAGREE, verdict.text)
        self.assertIn("gate accepted; the model refuses", verdict.text)

    def test_a_tampered_refusal_number_in_a_real_recording_is_rejected(self):
        source = REPO / "formal/traces/recordings/grant-refusals/transcript.jsonl"
        self.assertTrue(self.check_transcript(str(source), publish=(SHARED_BASE, 0)).agrees)
        records = [json.loads(line) for line in source.read_text().splitlines()]
        target = next(r for r in records if r["name"] == "trap" and r["args"]["hart"] == 3)
        self.assertEqual(target["args"]["tval"], 16)
        target["args"]["tval"] = 13
        folder = Path(tempfile.mkdtemp(dir=self.folder))
        shutil.copytree(str(source) + ".blobs", folder / "transcript.jsonl.blobs")
        tampered = folder / "transcript.jsonl"
        tampered.write_text("".join(json.dumps(r) + "\n" for r in records))
        verdict = self.check_transcript(str(tampered), publish=(SHARED_BASE, 0))
        self.assertEqual(verdict.status, conformance.DISAGREE, verdict.text)
        self.assertIn(f"seq={target['seq']}", verdict.text)
        self.assertIn("calls for unauthorized", verdict.text)

    def test_a_busy_activation_is_inconclusive(self):
        facts = " ".join(f"{name}=1" for name in conformance.FACTS)
        verdict = self.check_text(
            "positron-trace 1\nboot src=observed\n"
            "prepare constructor=none gate=ok issued_generation=1 issued_capability=1 "
            "src=observed\n"
            f"activate caller=port capability=1 generation=1 hart=2 io=0 {facts} "
            "gate=refused reason=busy src=observed\n")
        self.assertEqual(verdict.status, conformance.UNDETERMINED)
        self.assertIn("INCONCLUSIVE", verdict.text)

    def test_a_busy_prepare_is_counted_and_not_compared(self):
        text = ("positron-trace 1\nboot src=observed\n"
                "prepare constructor=none gate=refused reason=busy src=observed\n"
                "prepare constructor=none gate=ok issued_generation=1 issued_capability=1 "
                "phase=prepared src=observed\n")
        verdict = self.check_text(text)
        self.assertTrue(verdict.agrees, verdict.text)
        self.assertEqual(lean_summary(verdict.text)["environmental_refusals"], 1)
        # The busy refusal consumed nothing: claiming otherwise is a disagreement.
        verdict = self.check_text(text.replace("issued_generation=1", "issued_generation=2"))
        self.assertEqual(verdict.status, conformance.DISAGREE)

    # -- transcripts, end to end ---------------------------------------------

    def test_a_synthetic_handoff_agrees(self):
        path = (self.script().prepare(1, 1).poke().activate(1, descriptor(1))
                .nak("poke", {"addr": SCRATCH, "data": b"\0"}, "bad_state", 2)
                .ok("ack", {"generation": 1}).ok("finalize", {"generation": 1}).done())
        self.assertTrue(self.check_transcript(path).agrees)

    def test_gate_behaviour_the_model_forbids_is_reported(self):
        world = descriptor(1)
        late = {"capability": 1, "descriptor": descriptor(2).to_json()}
        cases = {
            "the first capability is zero":
                (self.script().prepare(1, 0), "gate issued capability 0; the model issues 1"),
            "a number is issued twice":
                (self.script().prepare(1).prepare(1),
                 "gate issued generation 1; the model issues 2"),
            "finalize with nothing activated":
                (self.script().prepare(1).ok("finalize", {"generation": 1}),
                 "gate accepted; the model refuses"),
            "activation without a prepare":
                (self.script().activate(1, world), "gate accepted; the model refuses"),
            "a stale capability is accepted":
                (self.script().prepare(1).prepare(2).activate(1, descriptor(2)),
                 "it would refuse with stale detail 1"),
            "a mutation is accepted while acknowledged":
                (self.script().prepare(1).activate(1, world).ok("ack", {"generation": 1}).poke(),
                 "fences them"),
            "a wrong NAK reason":
                (self.script().prepare(1).activate(1, world).nak("activate", late, "stale", 1),
                 "the model state calls for bad_state"),
            "a wrong phase in a NAK":
                (self.script().prepare(1).activate(1, world)
                 .nak("finalize", {"generation": 1}, "bad_state", 3),
                 "gate refused (bad_state); the model accepts"),
            "an activation the descriptor cannot support":
                (self.script().prepare(1).activate(1, descriptor(1, deadline_us=5)),
                 "it would refuse with bad_args"),
        }
        for name, (script, message) in cases.items():
            with self.subTest(case=name):
                verdict = self.check_transcript(script.done())
                self.assertEqual(verdict.status, conformance.DISAGREE, verdict.text)
                self.assertIn(message, verdict.text)

    def test_a_refusal_that_hides_a_phase_change_is_reported(self):
        # A stale acknowledgement is refused, and the next NAK shows the gate
        # is in ACKNOWLEDGED anyway.
        path = (self.script().prepare(1).activate(1, descriptor(1))
                .nak("ack", {"generation": 9}, "stale", 9)
                .nak("ack", {"generation": 1}, "bad_state", 3)
                .nak("poke", {"addr": SCRATCH, "data": b"\0"}, "bad_state", 2).done())
        verdict = self.check_transcript(path)
        self.assertEqual(verdict.status, conformance.DISAGREE, verdict.text)

    def test_inference_absorbs_a_missing_ack_and_says_so(self):
        """What inference costs. A port `ack` that never happened, followed by an
        accepted `finalize`, is explained as a local acknowledgement. The trace
        agrees; the only sign is one more event marked inferred."""
        path = (self.script().prepare(1).activate(1, descriptor(1))
                .ok("finalize", {"generation": 1}).done())
        projection = conformance.project(path)
        verdict = self.check_text(projection.trace)
        self.assertTrue(verdict.agrees, verdict.text)
        self.assertEqual(projection.inferred.get("ack"), 1)
        self.assertEqual(lean_summary(verdict.text)["inferred"], 2)

    # -- the committed recordings --------------------------------------------

    def test_committed_recordings_project_to_their_committed_traces(self):
        entries = conformance.load_manifest()
        self.assertGreaterEqual(len(entries), 5)
        for entry in entries:
            with self.subTest(recording=entry["name"]):
                projection = conformance.project_entry(entry)
                self.assertEqual(projection.status, entry["status"], projection.report())
                self.assertEqual(projection.inferred, entry.get("inferred", {}))
                if entry["status"] != "determined":
                    self.assertTrue(any(entry["because"] in reason
                                        for reason in projection.reasons), projection.reasons)
                    continue
                trace = REPO / entry["trace"]
                self.assertEqual(trace.read_text(encoding="utf-8"), projection.trace,
                                 "run `python3 -m tools.conformance corpus --write`")
                verdict = conformance.check(trace, self.checker)
                self.assertTrue(verdict.agrees, verdict.text)
                summary = lean_summary(verdict.text)
                self.assertEqual(summary["inferred"], sum(projection.inferred.values()))
                for key, want in entry.get("compared", {}).items():
                    self.assertEqual(summary[key], want, key)

    def test_the_m5_projection_matches_the_benchmarks_own_verdict(self):
        entry = next(e for e in conformance.load_manifest() if e["name"] == "m5-transition")
        verdict = json.loads((REPO / "bench/results/m5-transition/verdict.json").read_text())
        projection = conformance.project_entry(entry)
        issued = [dict(item.fields)["issued_generation"] for item in projection.events
                  if item.kind == "prepare"]
        self.assertEqual(issued, verdict["generations"])
        self.assertEqual(projection.inferred["timeout"],
                         verdict["parameters"]["forced_rollbacks"])
        self.assertEqual(projection.used["ack:ok"], verdict["parameters"]["successful_handoffs"])
        late = [elapsed >= deadline for elapsed, deadline in projection.rollback_timing]
        self.assertTrue(all(late), "an inferred rollback precedes its deadline on the host clock")

    def test_a_tampered_recording_is_rejected_at_the_tampered_event(self):
        source = REPO / "bench/results/m5-transition/transcript.jsonl"
        records = [json.loads(line) for line in source.read_text().splitlines()]
        target = next(r for r in records if r["name"] == "prepare" and r["seq"] > 400)
        target["result"]["capability"] -= 1  # a capability issued twice
        tampered = Path(self.folder) / "tampered.jsonl"
        tampered.write_text("".join(json.dumps(r) + "\n" for r in records))
        verdict = self.check_transcript(str(tampered), publish=(0x8060_0010, 0))
        self.assertEqual(verdict.status, conformance.DISAGREE)
        self.assertIn(f"seq={target['seq']}", verdict.text)
        self.assertIn("gate issued capability", verdict.text)

    def test_recordings_without_transition_verbs_are_reported_as_such(self):
        found = sorted((REPO / "bench/results/robustness").glob("*/transcript.jsonl"))
        found += sorted((REPO / "bench/results/adaptive-servo-v0").glob("*/machine/transcript.jsonl"))
        self.assertGreaterEqual(len(found), 10)
        for path in found:
            with self.subTest(recording=str(path.relative_to(REPO))):
                self.assertEqual(conformance.project(path).status, "no-transitions")


# --------------------------------------------------------------------------
# A booted gate
# --------------------------------------------------------------------------


class Session:
    """A recorded gate session with helpers for staging and expecting NAKs."""

    def __init__(self, folder: Path) -> None:
        from harness.rig.gateport import GatePortConfig, GatePortRig
        from harness.verbs.transcribe import TranscribingRig

        folder.mkdir(parents=True, exist_ok=True)
        self.work = tempfile.TemporaryDirectory()
        self.path = folder / "transcript.jsonl"
        raw = GatePortRig(GatePortConfig(kernel=str(GATE), workdir=self.work.name))
        self.transcript = Transcript(
            str(self.path), meta={"backend": raw.name, "capabilities": sorted(raw.capabilities)})
        self.rig = TranscribingRig(raw, self.transcript)
        self.images: dict[int, bytearray] = {}
        self.transcript.note(
            "conformance recording",
            gate_sha256=hashlib.sha256(GATE.read_bytes()).hexdigest())
        try:
            self.rig.hello()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        try:
            self.rig.close()
        finally:
            self.transcript.close()
            self.work.cleanup()

    def reset(self) -> None:
        self.rig.reset()
        self.images.clear()

    def stage(self, base: int, generation: int, code: bytes, capsule: bytes = b"",
              **changes) -> WorldDescriptor:
        image = self.images.setdefault(base, bytearray(CELL_SIZE))
        code, capsule = code.ljust(CODE_AREA, b"\0"), capsule.ljust(CAPSULE_LEN, b"\0")
        image[ENTRY:ENTRY + CODE_AREA] = code
        image[CAPSULE:CAPSULE + CAPSULE_LEN] = capsule
        self.call(self.rig.poke, base + ENTRY, code)
        self.call(self.rig.poke, base + CAPSULE, capsule)
        return descriptor(generation, base, cell_hash=hashlib.sha256(image).digest(), **changes)

    def call(self, verb, *args, **named):
        """Issue a verb, asking again while the gate answers BUSY.

        The gate at 88c9df4 took the transition lock with a single attempt and
        could answer BUSY to any verb. The current gate waits a bounded time,
        so a BUSY here is rare; each one is still recorded.
        """
        for _ in range(50):
            try:
                return verb(*args, **named)
            except VerbError as error:
                if error.reason is not Nak.BUSY:
                    raise
                time.sleep(0.002)
        raise AssertionError("the gate stayed BUSY")

    def refused(self, reason: Nak, verb, *args) -> None:
        try:
            self.call(verb, *args)
        except VerbError as error:
            if error.reason is not reason:
                raise AssertionError(f"expected {reason.name}, got {error.reason.name}") from error
        else:
            raise AssertionError(f"expected {reason.name}, but the gate accepted")

    def published(self, generation: int, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if int.from_bytes(self.rig.peek(SHARED_BASE, 8), "little") == generation:
                return
            time.sleep(0.005)
        raise AssertionError(f"generation {generation} was never published")

    def frozen(self, hart: int, reason: Nak, timeout: float = 3.0) -> None:
        """Wait for `hart` to freeze at its ecall with `reason` in `tval`."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for item in self.rig.poll_events(0.05):
                if item.name == "trap" and item.fields.get("hart") == hart:
                    got = item.fields.get("tval")
                    if got != reason:
                        raise AssertionError(
                            f"hart {hart} froze with tval {got}, expected {reason.name}")
                    return
        raise AssertionError(f"hart {hart} was never reported frozen")

    def confine(self, hart: int = 1, cell: int = BUILDER_SETTING) -> None:
        """Give a hart the world a grant will bind. Finalize clears it again."""
        self.call(self.rig.sysreg, "pmpcell", "w", cell, hart=hart)
        self.call(self.rig.sysreg, "pmpshared", "w", SHARED_SETTING, hart=hart)

    def become(self, capability: int, world: WorldDescriptor, hart: int = 1,
               base: int = CELL_B) -> None:
        """`hart` invokes PXBECOME from `base`, presenting `world`."""
        rig, call = self.rig, self.call
        call(rig.poke, base, BECOME)
        call(rig.poke, base + 0x1000, world.encode())
        call(rig.poke, base + 0x1800, bytes(8))
        call(rig.run, hart, base, {
            "a0": capability, "a1": base + 0x1000, "a2": 112, "a3": base | 16,
            "a4": base + 0x1800, "a5": 0xBEEF, "sp": base + CELL_SIZE,
            "a7": LOCAL_BECOME_MAGIC,
        }, Priv.S)

    def complete(self) -> None:
        """Every frame the gate sent arrived: no reply or trap event is missing."""
        if self.call(self.rig.sysreg, "portdrops") != 0:
            raise AssertionError("the gate abandoned a frame during the recording")

    def rollback(self, world: WorldDescriptor, predecessor: int, previous_cell: int) -> None:
        """Wait for the actual rollback and read both logical and physical state."""
        def read(csr: str) -> int:
            return self.call(self.rig.sysreg, csr, hart=world.hart)

        if (read("phase"), read("authority")) != (2, world.generation):
            raise AssertionError("the provisional handoff was not visible")
        deadline = time.monotonic() + world.deadline_us / 1_000_000 + 3
        while read("phase") != 0:
            if time.monotonic() >= deadline:
                raise AssertionError("the gate did not report rollback completion")
            time.sleep(0.025)
        actual = read("authority"), read("pmpcell")
        if actual != (predecessor, previous_cell):
            raise AssertionError(f"wrong generation or PMP after rollback: {actual!r}")

    def handoff(self, generation: int) -> None:
        """The successor published; the operator acknowledges and finalizes."""
        self.published(generation)
        self.refused(Nak.BAD_STATE, self.rig.poke, SCRATCH, b"\x5a")
        self.call(self.rig.ack, generation)
        self.call(self.rig.finalize, generation)
        # The next constructor's cell contains this world's cell, and a local
        # become is refused while another running hart holds part of it.
        self.call(self.rig.park, 2)
        self.call(self.rig.poke, SHARED_BASE, bytes(8))


def drive_remote(session: Session) -> None:
    """Every transition verb on the port, accepted and refused."""
    rig, refused, call = session.rig, session.refused, session.call
    to_shared = struct.pack("<Q", SHARED_BASE)
    call(rig.poke, SHARED_BASE, bytes(8))
    refused(Nak.BAD_STATE, rig.activate, 1, descriptor(1))
    refused(Nak.BAD_STATE, rig.ack, 1)
    refused(Nak.BAD_STATE, rig.finalize, 1)

    # A clean handoff, probed with every wrong verb on the way.
    one = call(rig.prepare)
    world = session.stage(CELL_A, one.generation, PUBLISH, to_shared, deadline_us=5_000_000)
    call(rig.activate, one.capability, world)
    session.published(one.generation)
    refused(Nak.BAD_STATE, rig.poke, SCRATCH, b"\x5a")
    refused(Nak.BAD_STATE, rig.prepare)
    refused(Nak.BAD_STATE, rig.activate, one.capability, world)
    refused(Nak.BAD_STATE, rig.finalize, one.generation)
    refused(Nak.STALE, rig.ack, one.generation + 1)
    call(rig.ack, one.generation)
    refused(Nak.BAD_STATE, rig.poke, SCRATCH, b"\x5a")
    refused(Nak.BAD_STATE, rig.ack, one.generation)
    refused(Nak.BAD_STATE, rig.prepare)
    refused(Nak.STALE, rig.finalize, one.generation + 1)
    call(rig.finalize, one.generation)
    refused(Nak.BAD_STATE, rig.finalize, one.generation)

    # An abandoned identity, a replayed descriptor, an illegal descriptor, and
    # staged bytes that do not match: the last one consumes the identity.
    abandoned = call(rig.prepare)
    live = call(rig.prepare)
    world = session.stage(CELL_B, live.generation, SPIN)
    refused(Nak.STALE, rig.activate, abandoned.capability, world)
    refused(Nak.STALE, rig.activate, live.capability,
            replace(world, generation=abandoned.generation))
    refused(Nak.BAD_ARGS, rig.activate, live.capability, replace(world, hart=9))
    refused(Nak.BAD_ARGS, rig.activate, live.capability,
            replace(world, shared_cell=0x8000_0000 | 16))
    refused(Nak.HASH_MISMATCH, rig.activate, live.capability,
            replace(world, cell_hash=bytes(32)))
    refused(Nak.BAD_STATE, rig.activate, live.capability, world)

    # A successor that never acknowledges.
    lost = call(rig.prepare)
    world = session.stage(CELL_B, lost.generation, SPIN, deadline_us=750_000)
    call(rig.activate, lost.capability, world)
    refused(Nak.BAD_STATE, rig.poke, SCRATCH, b"\x5a")
    session.rollback(world, one.generation, CELL_A | 16)
    refused(Nak.BAD_STATE, rig.ack, lost.generation)
    refused(Nak.BAD_STATE, rig.finalize, lost.generation)

    # An I/O-bearing successor: the port cannot acknowledge it, and it is
    # rolled back with its device authority still withheld.
    withheld = call(rig.prepare)
    world = session.stage(CELL_B, withheld.generation, SPIN, io_cell=IO_SETTING,
                          deadline_us=750_000)
    call(rig.activate, withheld.capability, world)
    if call(rig.sysreg, "pmpio", hart=2) != 0:
        raise AssertionError("a provisional successor holds its I/O cell")
    refused(Nak.BAD_ARGS, rig.ack, withheld.generation)
    session.rollback(world, one.generation, CELL_A | 16)

    # An I/O-bearing successor that acknowledges for itself.
    owner = call(rig.prepare)
    world = session.stage(CELL_B, owner.generation, PUBLISH_ACK,
                          to_shared + struct.pack("<Q", LOCAL_ACK_MAGIC),
                          io_cell=IO_SETTING, deadline_us=5_000_000)
    call(rig.activate, owner.capability, world)
    session.published(owner.generation)
    deadline = time.monotonic() + 3
    while call(rig.sysreg, "pmpio", hart=2) != IO_SETTING:
        if time.monotonic() > deadline:
            raise AssertionError("the successor never acknowledged locally")
        time.sleep(0.005)
    refused(Nak.BAD_STATE, rig.ack, owner.generation)
    call(rig.finalize, owner.generation)
    call(rig.poke, SCRATCH, b"\x5a")
    session.complete()


def drive_local(session: Session) -> None:
    """A granted local become that is acknowledged, then one that rolls back."""
    rig, call = session.rig, session.call
    to_shared = struct.pack("<Q", SHARED_BASE)
    call(rig.poke, SHARED_BASE, bytes(8))

    session.confine()
    kept = call(rig.prepare, 1)
    world = session.stage(CELL_A, kept.generation, PUBLISH, to_shared, deadline_us=5_000_000)
    session.become(kept.capability, world)
    session.handoff(kept.generation)

    session.reset()
    call(rig.poke, SHARED_BASE, bytes(8))
    session.confine()
    lost = call(rig.prepare, 1)
    world = session.stage(CELL_A, lost.generation, PUBLISH, to_shared, deadline_us=750_000)
    session.become(lost.capability, world)
    session.published(lost.generation)
    session.refused(Nak.BAD_STATE, rig.poke, SCRATCH, b"\x5a")
    session.rollback(world, 0, 0)
    session.refused(Nak.BAD_STATE, rig.ack, lost.generation)
    if int.from_bytes(call(rig.peek, CELL_B + 0x1800, 8), "little") != 0xBEEF:
        raise AssertionError("the constructor did not resume after its ecall")
    # The rollback spent the grant with the identity: the operator starts again.
    call(rig.prepare)
    session.complete()


def drive_refusals(session: Session) -> None:
    """Every way the gate refuses a local become, and what stays usable after."""
    rig, call, refused = session.rig, session.call, session.refused
    to_shared = struct.pack("<Q", SHARED_BASE)
    call(rig.poke, SHARED_BASE, bytes(8))

    # Nothing is prepared: no hart holds a grant.
    session.confine()
    world = session.stage(CELL_A, 1, PUBLISH, to_shared, deadline_us=5_000_000)
    session.become(1, world)
    session.frozen(1, Nak.UNAUTHORIZED)

    # A remote-only identity. The constructor is refused; the port is not.
    remote = call(rig.prepare)
    world = session.stage(CELL_A, remote.generation, PUBLISH, to_shared, deadline_us=5_000_000)
    session.become(remote.capability, world)
    session.frozen(1, Nak.UNAUTHORIZED)
    call(rig.activate, remote.capability, world)
    session.handoff(remote.generation)

    # Hart 1 is named. Hart 3, confined elsewhere, knows the capability and
    # asks first. Its refusal costs hart 1 nothing.
    session.confine()
    session.confine(3, OTHER_CELL | 17)
    named = call(rig.prepare, 1)
    world = session.stage(CELL_A, named.generation, PUBLISH, to_shared, deadline_us=5_000_000)
    session.become(named.capability, world, hart=3, base=OTHER_CELL + CELL_SIZE)
    session.frozen(3, Nak.UNAUTHORIZED)
    session.become(named.capability, world)
    session.handoff(named.generation)

    # A grant that runs out. The identity is still the operator's to activate.
    session.confine()
    brief = call(rig.prepare, 1, 1_000)
    world = session.stage(CELL_A, brief.generation, PUBLISH, to_shared, deadline_us=5_000_000)
    time.sleep(0.05)
    session.become(brief.capability, world)
    session.frozen(1, Nak.STALE)
    call(rig.activate, brief.capability, world)
    session.handoff(brief.generation)

    # The grant binds the world the constructor held when it was named. Change
    # the world and the hart is refused; put it back and the same grant works.
    session.confine()
    bound = call(rig.prepare, 1)
    world = session.stage(CELL_A, bound.generation, PUBLISH, to_shared, deadline_us=5_000_000)
    call(rig.sysreg, "pmpshared", "w", 0, hart=1)
    session.become(bound.capability, world)
    session.frozen(1, Nak.UNAUTHORIZED)
    call(rig.sysreg, "pmpshared", "w", SHARED_SETTING, hart=1)
    session.become(bound.capability, world)
    session.handoff(bound.generation)

    # A live grant does not take the identity away from the operator.
    session.confine()
    shared = call(rig.prepare, 1)
    world = session.stage(CELL_A, shared.generation, PUBLISH, to_shared, deadline_us=5_000_000)
    call(rig.activate, shared.capability, world)
    session.handoff(shared.generation)

    # A descriptor the gate rejects, corrected and retried inside one grant.
    session.confine()
    retried = call(rig.prepare, 1)
    world = session.stage(CELL_A, retried.generation, PUBLISH, to_shared, deadline_us=5_000_000)
    session.become(retried.capability, replace(world, hart=1))
    session.frozen(1, Nak.BAD_ARGS)
    session.become(retried.capability + 1, world)
    session.frozen(1, Nak.STALE)
    session.become(retried.capability, world)
    session.handoff(retried.generation)

    # Nominations the gate does not accept allocate nothing.
    refused(Nak.BAD_ARGS, rig.prepare, 3)       # finalize left hart 3 unconfined
    refused(Nak.BAD_ARGS, rig.prepare, 7)       # no such hart
    session.confine()
    refused(Nak.BAD_ARGS, rig.prepare, 1, 999)  # under a millisecond

    # Staged bytes that do not match: the refusal consumes identity and grant.
    spent = call(rig.prepare, 1)
    world = session.stage(CELL_A, spent.generation, PUBLISH, to_shared, deadline_us=5_000_000)
    session.become(spent.capability, replace(world, cell_hash=bytes(32)))
    session.frozen(1, Nak.HASH_MISMATCH)
    session.become(spent.capability, world)
    session.frozen(1, Nak.UNAUTHORIZED)
    refused(Nak.BAD_STATE, rig.activate, spent.capability, world)
    fresh = call(rig.prepare)
    if fresh.generation != spent.generation + 1:
        raise AssertionError("a refused nomination or activation allocated an identity")
    session.complete()


LIVE_SCENARIOS = {
    "grant-port": drive_remote,
    "grant-local": drive_local,
    "grant-refusals": drive_refusals,
}


def record(name: str, folder: Path):
    driver = LIVE_SCENARIOS[name]
    if (folder / "transcript.jsonl").exists():
        raise FileExistsError(f"{folder} already has a recording")
    session = Session(folder)
    try:
        return driver(session)
    finally:
        session.close()


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(GATE.exists(), "no gate image under build/")
@unittest.skipUnless(shutil.which("qemu-system-riscv64"), "qemu-system-riscv64 is not installed")
@unittest.skipUnless(shutil.which("lake"),
                     "lake is not installed; the Lean conformance checker cannot be built")
class LiveGateTests(unittest.TestCase):
    """Fresh recordings of a booted gate, checked the same way as the committed ones."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.checker = conformance.build_checker()

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def checked(self, name: str):
        outcome = record(name, self.folder)
        projection = conformance.project(self.folder / "transcript.jsonl",
                                         publish=(SHARED_BASE, 0))
        return outcome, projection

    def agree(self, projection: conformance.Projection) -> dict[str, int]:
        self.assertEqual(projection.status, "determined", projection.report())
        self.assertEqual(len(projection.rules), 1, projection.rules)
        self.assertIn("reports gate version", projection.rules[0])
        self.assertTrue(projection.rules[0].startswith("enforced"), projection.rules[0])
        trace = self.folder / "live.trace"
        trace.write_text(projection.trace, encoding="utf-8")
        verdict = conformance.check(trace, self.checker)
        self.assertTrue(verdict.agrees, verdict.text + "\n" + projection.trace)
        return lean_summary(verdict.text)

    def test_port_refusals_and_rollbacks_agree_with_the_model(self):
        _, projection = self.checked("grant-port")
        summary = self.agree(projection)
        self.assertEqual(projection.inferred,
                         {"boot": 1, "abandon": 1, "deadline": 2, "timeout": 2, "ack": 1})
        refusals = sum(count for name, count in projection.used.items()
                       if name.split(":")[0] in ("prepare", "activate", "ack", "finalize")
                       and not name.endswith(":ok"))
        self.assertEqual(refusals, 21)
        self.assertGreaterEqual(summary["refusal_reasons"], refusals)
        self.assertEqual(projection.used["sysreg:authority"], 4)
        direct = conformance.project(self.folder / "transcript.jsonl")
        self.assertNotIn("assumed=authority", direct.trace)
        self.assertEqual(self.agree(direct)["authorities"], 4)

    def test_granted_local_becomes_agree_with_the_model(self):
        _, projection = self.checked("grant-local")
        self.agree(projection)
        self.assertEqual(projection.inferred,
                         {"boot": 1, "activate": 2, "deadline": 1, "timeout": 1})
        self.assertFalse(any("predates" in text for text in projection.assumptions),
                         "the constructor is the one `prepare` named, not an assumption")
        self.assertEqual(projection.trace.count("prepare constructor=1 gate=ok"), 2)
        self.assertEqual(projection.used["sysreg:authority"], 2)

    def test_refused_local_becomes_are_settled_by_their_refusal_number(self):
        _, projection = self.checked("grant-refusals")
        summary = self.agree(projection)
        used = {name: count for name, count in projection.used.items()
                if name.startswith("become:") or name == "prepare:bad_args"}
        self.assertEqual(used, {"become:unauthorized": 5, "become:stale": 2,
                                "become:bad_args": 1, "become:hash_mismatch": 1,
                                "prepare:bad_args": 3})
        self.assertEqual(projection.inferred,
                         {"boot": 1, "activate": 3, "grant_expire": 1, "abandon": 1})
        self.assertEqual(projection.unprojected, 0)
        self.assertIn("caller=hart:1:displaced", projection.trace)
        self.assertGreaterEqual(summary["refusal_reasons"], 9 + 3)


def main(argv: list[str]) -> int:
    if argv[:1] != ["record"]:
        unittest.main()
        return 0
    names = argv[1:] or sorted(LIVE_SCENARIOS)
    if any(name not in LIVE_SCENARIOS for name in names):
        raise SystemExit(f"Choose from {', '.join(sorted(LIVE_SCENARIOS))}")
    parent = Path(tempfile.mkdtemp(prefix="conformance-", dir=REPO / "build"))
    for name in names:
        folder = parent / name
        outcome = record(name, folder)
        print(f"recorded {folder.relative_to(REPO)} (returned {outcome!r})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
