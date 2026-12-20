"""Conformance of both resident workers, the folder service and the x86 witnesses."""

import hashlib
import io
import itertools
import json
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from bench import note_witness, x86_note
from harness import ganglion
from harness.cockpit import revisions as rev
from harness.workspace import Offer
from tests.git_history import require_revision
from tools import touch_observer, usb_programs

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "bench/results/workspace"


def graphs():
    # Every ordered list of 0–3 offers on three facts, including repetitions,
    # cycles and unreachable goals. Then use all eight facts and longer routes.
    for count in range(4):
        for edges in itertools.product(
            itertools.product(range(3), repeat=2), repeat=count
        ):
            for known in range(8):
                for goal in range(3):
                    yield goal, known, edges
    yield 7, 1, [(i, i + 1) for i in range(7)] + [(7, 0)]
    rng = random.Random(0)
    for _ in range(2000):
        yield (
            rng.randrange(8),
            rng.randrange(256),
            [(rng.randrange(8), rng.randrange(8)) for _ in range(8)],
        )


def conformance():
    worker = ganglion.Worker()
    for goal, known, edges in graphs():
        facts = {str(i) for i in range(8) if known & (1 << i)}
        offers = [
            ganglion.Action(str(i), "test", str(a), str(b))
            for i, (a, b) in enumerate(edges, 1)
        ]
        choice = worker.choose(str(goal), facts, offers)
        row = [goal, known, len(edges), int(choice.operation) if choice else 0]
        yield " ".join(map(str, row + list(itertools.chain.from_iterable(edges))))


class Resident(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "native C compiler required")
    def test_both_workers_and_revision_owner(self):
        reference = json.loads((ARCHIVE / "portable.json").read_bytes())[
            "worker_sha256"
        ]
        self.assertEqual(
            hashlib.sha256(Path(ganglion.__file__).read_bytes()).hexdigest(), reference
        )
        with tempfile.TemporaryDirectory() as tmp:
            test = Path(tmp) / "notebook"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    ROOT / "tests/native/notebook.c",
                    "-o",
                    test,
                ],
                check=True,
            )
            subprocess.run(
                [test], input="\n".join(conformance()), text=True, check=True
            )

    def test_wrapping_and_last_caret(self):
        self.assertEqual(note_witness.layout("w" * 30 + "a\n"), ["w" * 30, "a", ""])
        self.assertEqual(len(note_witness.layout(x86_note.EDITED + ".")), 5)
        with self.assertRaises(ValueError):
            note_witness.layout("\n" * 5)


class Service(unittest.IsolatedAsyncioTestCase):
    async def test_screen_settles_at_the_first_readable_value_even_when_wrong(self):
        read = Mock(side_effect=["???", "123", "789"])
        self.assertEqual(await x86_note.visible(read, str.isdecimal), "123")
        self.assertEqual(read.call_count, 2)

    def setUp(self):
        self.op = SimpleNamespace(request=AsyncMock())
        self.store = Mock()
        self.store.probe.return_value = Offer(6, None, 1, "prepared", reopen=True)
        self.peer = rev.RevisionPeer(self.store)
        self.append = rev.Request(
            self.peer.folder, 7, 1, rev.Step.APPEND, rev.Phase.WAITING
        )
        self.read = rev.Request(self.peer.folder, 7, 2, rev.Step.CHECK, rev.Phase.SENT)

    async def test_dispatch_requires_claim(self):
        op, request = self.op, self.append
        payload = b"x" * rev.LIMIT
        op.request.side_effect = [SimpleNamespace(data=payload), TimeoutError()]
        with self.assertRaises(TimeoutError):
            await self.peer.serve(op, request)
        self.store.put.assert_not_called()
        self.assertEqual(
            op.request.await_args_list, [call(offset=25), call(12, 19, request.ticket)]
        )

    async def test_new_head_and_attachment_preserve_request(self):
        self.store.probe.return_value = Offer(7, None, 1, "changed", reopen=True)
        self.assertEqual(await self.peer.serve(self.op, self.append), rev.Step.WAIT)
        with self.assertRaises(ValueError):
            await rev.RevisionPeer(self.store).serve(self.op, self.append)
        self.op.request.assert_not_called()
        self.store.put.assert_not_called()

    async def test_changed_capacity_or_lifetime(self):
        for limit, remaining, reopen in [
            (111, 1, True),
            (None, 0, True),
            (None, 1, False),
        ]:
            self.store.probe.return_value = Offer(
                6, limit, remaining, "", reopen=reopen
            )
            self.assertEqual(await self.peer.serve(self.op, self.append), rev.Step.WAIT)
        self.store.put.assert_not_called()
        self.op.request.assert_not_called()

    async def test_no_progress_without_observation(self):
        self.store.read.side_effect = FileNotFoundError()
        self.assertEqual(await self.peer.serve(self.op, self.read), rev.Step.WAIT)
        self.store.put.assert_not_called()
        self.op.request.assert_not_called()

    async def test_only_frozen_bytes_sent_back_for_comparison(self):
        payload = b"x" * rev.LIMIT
        self.op.request.return_value = SimpleNamespace(data=payload)
        self.assertEqual(await self.peer.serve(self.op, self.append), rev.Step.APPEND)
        self.store.put.assert_called_once_with(7, payload)
        self.store.read.return_value = payload
        self.assertEqual(await self.peer.serve(self.op, self.read), rev.Step.CHECK)
        self.op.request.assert_awaited_with(12, 20, self.read.ticket + payload)

    async def test_bound_both_directions(self):
        for payload in (b"", b"x" * (rev.LIMIT + 1)):
            self.op.request.return_value = SimpleNamespace(data=payload)
            self.store.read.return_value = payload
            for request in (self.append, self.read):
                with self.assertRaises(ValueError):
                    await self.peer.serve(self.op, request)
        self.store.put.assert_not_called()

    async def test_decode_status(self):
        t = self.read
        raw = rev.STATUS.pack(b"REV1", t.folder, t.revision, t.epoch, t.step, t.phase)
        self.op.request.return_value = SimpleNamespace(data=raw)
        self.assertEqual(await rev.status(self.op), t)
        for bad in (
            raw[:-1],
            b"REV0" + raw[4:],
            raw + b"x",
            rev.STATUS.pack(b"REV1", 0, 1, 1, 1, 1),
            rev.STATUS.pack(b"REV1", 1, 111111111, 1, 0, 0),
            rev.STATUS.pack(b"REV1", 1, 1, 1, 1, 2),
            rev.STATUS.pack(b"REV1", 1, 1, 1, 2, 1),
            rev.STATUS.pack(b"REV1", 1, 1, 1, 7, 1),
        ):
            self.op.request.return_value = SimpleNamespace(data=bad)
            with self.assertRaises(ValueError):
                await rev.status(self.op)


class Evidence(unittest.TestCase):
    @staticmethod
    def complete_record():
        row = json.loads((ARCHIVE / "x86-preload-kvm.json").read_bytes())
        name = "positron-00000001.txt"
        digest = hashlib.sha256(x86_note.REQUESTED).hexdigest()
        frames = [dict(note_witness.expected(*state), age="1", value="99")
                  for state in x86_note.frame_script()]
        row["witness"] = {
            "interval_ns": [0, row["offline_ms"] * 1_000_000],
            "links": [[1, 100, True], [1, 100, True]],
            "frames": frames,
            "refusals": [[0, 25, 1], [12, 18, 1], [12, 19, 1], [0, 25, 1]],
            "statuses": [[0, 1, 0, 0], [0, 4, 0, 1], [1, 5, 1, 1], [1, 6, 1, 1],
                         [1, 9, 0, 2], [1, 10, 2, 2], [1, 11, 0, 3], [1, 12, 0, 3]],
            "store": [["put", 1, digest], ["linked", name], ["disconnect", True],
                      ["directory synced", name], ["read", 1, digest]],
            "other_store": [],
            "view": "map",
            "pin": "2",
            "outlines": [2],
            "pad_sha256": hashlib.sha256(b"789").hexdigest(),
            "reopened": [[name, digest]],
        }
        return row

    def test_both_receivers_and_accelerators(self):
        builds = set()
        for receiver, source, base in [
            ("original", touch_observer.SOURCE, 3677),
            (
                "preload",
                touch_observer.PRELOAD_SOURCE,
                json.loads(usb_programs.MANIFEST.read_bytes())["lines"],
            ),
        ]:
            for accel in ("kvm", "tcg"):
                path = ARCHIVE / f"x86-{receiver}-{accel}.json"
                row = json.loads(path.read_bytes())
                self.assertEqual((row["receiver"], row["platform"]), (source, accel))
                build = row["build"]
                self.assertEqual(build["baseline"], touch_observer.GEN13_SHA)
                self.assertEqual(
                    build["handoff_lines"], base + sum(build["lines"].values())
                )
                self.assertLessEqual(build["body_bytes"], 32768)
                builds.add(build["sha256"])
                for name, digest in build["sources"].items():
                    if name == "note.c":
                        continue  # Exact historical bytes are checked separately below.
                    content = (ROOT / "bench/operator" / name).read_bytes()
                    self.assertEqual(hashlib.sha256(content).hexdigest(), digest)
                self.assertEqual(row["retries"], 0)
                summary = x86_note.score(row)
                self.assertTrue(all(summary["reported_checks"].values()), summary)
                self.assertEqual({k for k, v in summary["checks"].items() if v is True},
                                 {"latency", "graph"})
                self.assertIsNone(summary["checks"]["disconnected"])
        self.assertEqual(len(builds), 1)

    def test_historical_notebook_source(self):
        require_revision(self, x86_note.SOURCE)
        digest = hashlib.sha256(x86_note.measured_source()).hexdigest()
        for receiver in ("original", "preload"):
            for accel in ("kvm", "tcg"):
                path = ARCHIVE / f"x86-{receiver}-{accel}.json"
                row = json.loads(path.read_bytes())
                self.assertEqual(row["build"]["sources"]["note.c"], digest)

    def test_reject_incomplete_or_wrong_evidence(self):
        for key, damage in [
            ("minute", lambda r: r["report"].update(edit_span_ms=59999)),
            ("disconnected", lambda r: r.update(detached=False)),
            ("edits", lambda r: r.update(coherent_frames=118)),
            (
                "latency",
                lambda r: r["report"]["draw_us"].__setitem__(
                    slice(0, 10), [50000] * 10
                ),
            ),
            ("graph", lambda r: r["report"].update(max_window_ms=1501)),
            ("handoff", lambda r: r["observations"].pop(2)),
            ("controls", lambda r: r["refused"].update(stale_ticket=False)),
            ("interrupted", lambda r: r.update(cut_before_directory_sync=False)),
            ("single_copy", lambda r: r["writes"].append(2)),
            ("verified", lambda r: r.update(reopened=False)),
            ("dashboard", lambda r: r.update(pad_intact=False)),
        ]:
            with self.subTest(key=key):
                row = self.complete_record()
                damage(row)
                checks = x86_note.score(row)["checks"]
                self.assertEqual([k for k, v in checks.items() if not v], [key])

    def test_unmodified_success_flags_cannot_hide_damaged_observations(self):
        full = self.complete_record()
        self.assertEqual(len(full["witness"]["frames"]), 119)
        self.assertTrue(all(x86_note.score(full)["checks"].values()))
        for key, damage in [
            ("minute", lambda w: w["interval_ns"].__setitem__(1, 100)),
            ("disconnected", lambda w: w["links"][1].__setitem__(1, 101)),
            ("edits", lambda w: w["frames"][76].update(caret="wrong")),
            ("edits", lambda w: w["frames"].pop()),
            ("edits", lambda w: w["frames"][5].update(text="wrong")),
            ("edits", lambda w: w["frames"][5].update(age="2000")),
            ("handoff", lambda w: w["statuses"][3].__setitem__(1, 5)),
            ("controls", lambda w: w["refusals"].pop()),
            ("interrupted", lambda w: w["store"].reverse()),
            ("single_copy", lambda w: w["store"][-1].__setitem__(2, "wrong")),
            ("verified", lambda w: w["reopened"].clear()),
            ("dashboard", lambda w: w.update(outlines=[3])),
        ]:
            with self.subTest(key=key):
                row = self.complete_record()
                damage(row["witness"])
                score = x86_note.score(row)
                self.assertTrue(all(score["reported_checks"].values()))
                self.assertFalse(score["checks"][key])

    def test_failure_writes_nothing_and_success_never_replaces_a_record(self):
        output = Path(self.enterContext(tempfile.TemporaryDirectory())) / "report.json"
        self.enterContext(patch("sys.stdout", io.StringIO()))
        self.enterContext(patch("sys.stderr", io.StringIO()))
        self.enterContext(patch("sys.argv", ["x86_note", "--accel", "tcg", "--output", str(output)]))
        with patch.object(x86_note, "run", return_value=self.complete_record() | {"detached": False}), \
                self.assertRaises(SystemExit):
            x86_note.main()
        self.assertFalse(output.exists())
        full = self.complete_record()
        with patch.object(x86_note, "run", return_value=full):
            x86_note.main()
        self.assertEqual(json.loads(output.read_bytes()), full)
        with patch.object(x86_note, "run") as run, self.assertRaises(SystemExit):
            x86_note.main()
        run.assert_not_called()
        self.assertEqual(json.loads(output.read_bytes()), full)

    def test_no_cherry_picking_timings(self):
        row = json.loads((ARCHIVE / "x86-preload-tcg.json").read_bytes())
        row["report"]["draw_us"].pop()
        with self.assertRaisesRegex(ValueError, "timings"):
            x86_note.score(row)
