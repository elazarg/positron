"""Restarting the Linux peer with a still-running notebook."""

import json
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from bench import peer_restart as trial
from harness.cockpit import revisions as rev
from harness.worlds.native.folders import MARKER
from harness.worlds.native.linux import Folder

ARCHIVE = Path(__file__).resolve().parents[1] / "bench/results/workspace"


def report(folder, step=rev.Step.WAIT, phase=rev.Phase.SENT, epoch=2):
    return SimpleNamespace(data=rev.STATUS.pack(b"REV1", folder, 1, epoch, step, phase))


@unittest.skipUnless(sys.platform == "linux", "Directory descriptor trial")
class Resume(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "selected"
        self.op = SimpleNamespace(request=AsyncMock())

    async def test_resume_never_creates_missing_directory_or_marker(self):
        for exists in (False, True):
            if exists:
                self.path.mkdir()
            with (
                self.assertRaises(FileNotFoundError),
                rev.RevisionPeer.for_folder(self.path),
            ):
                self.fail("Missing identity")
            self.assertEqual(self.path.exists(), exists)
            if exists:
                self.assertEqual(list(self.path.iterdir()), [])

    async def test_marked_directory_outlives_path_but_a_copy_is_different(self):
        with rev.RevisionPeer.for_folder(self.path, create=True) as peer:
            folder = peer.folder
        other = self.path.rename(self.path.with_name("moved"))
        self.path.mkdir()
        (self.path / MARKER).write_bytes((other / MARKER).read_bytes())
        self.op.request.return_value = report(folder)
        with (
            rev.RevisionPeer.for_folder(self.path) as substitute,
            self.assertRaisesRegex(ValueError, "attachment changed"),
        ):
            await substitute.resume(self.op)
        self.op.request.assert_awaited_once_with(offset=24)
        self.assertEqual(list(self.path.iterdir()), [self.path / MARKER])
        with rev.RevisionPeer.for_folder(other) as original:
            self.assertEqual(original.folder, folder)

    async def test_ordinary_service_is_still_ephemeral(self):
        with (
            rev.RevisionPeer.for_folder(self.path, create=True) as bound,
            rev.RevisionPeer.for_folder(self.path) as reopened,
        ):
            self.assertEqual(bound.folder, reopened.folder)
        self.assertNotEqual(
            rev.RevisionPeer(None).folder, rev.RevisionPeer(None).folder
        )

    async def test_no_authority_from_rebooted_guest(self):
        self.op.request.return_value = report(0, phase=rev.Phase.IDLE)
        with (
            rev.RevisionPeer.for_folder(self.path, create=True) as peer,
            self.assertRaisesRegex(ValueError, "attachment changed"),
        ):
            await peer.resume(self.op)
        self.op.request.assert_awaited_once_with(offset=24)

    async def test_claimed_request_needs_no_write_or_write_probe(self):
        with rev.RevisionPeer.for_folder(self.path, create=True) as peer:
            folder = peer.folder
        with (
            patch.object(Folder, "probe", side_effect=AssertionError("probe")),
            patch.object(Folder, "put", side_effect=AssertionError("put")),
            rev.RevisionPeer.for_folder(self.path) as resumed,
        ):
            self.op.request.side_effect = [
                report(folder),
                None,
                report(folder, rev.Step.CHECK, epoch=3),
                None,
            ]
            request = await resumed.resume(self.op)
            self.assertEqual(await resumed.serve(self.op, request), rev.Step.WAIT)
            (self.path / Folder.filename(2)).write_bytes(b"later")
            (self.path / Folder.filename(1)).write_bytes(b"first")
            self.assertEqual(await resumed.serve(self.op, request), rev.Step.CHECK)
        self.assertEqual(
            self.op.request.await_args_list,
            [
                call(offset=24),
                call(12, 18, rev.OFFER.pack(folder, 0)),
                call(offset=24),
                call(12, 20, rev.TICKET.pack(folder, 1, 3) + b"first"),
            ],
        )

    async def test_marker_change_after_reopen_stops_read(self):
        with rev.RevisionPeer.for_folder(self.path, create=True) as peer:
            self.op.request.side_effect = [
                report(peer.folder),
                None,
                report(peer.folder, rev.Step.CHECK),
            ]
            request = await peer.resume(self.op)
            (self.path / MARKER).write_bytes(b"changed identity")
            with self.assertRaisesRegex(ValueError, "unavailable"):
                await peer.serve(self.op, request)
            self.assertEqual(self.op.request.await_count, 3)


class Recorded(unittest.TestCase):
    def test_evidence_and_counterexamples(self):
        for accel in ("kvm", "tcg"):
            data = json.loads((ARCHIVE / f"peer-restart-{accel}.json").read_bytes())
            previous = json.loads((ARCHIVE / f"peer-{accel}.json").read_bytes())
            self.assertEqual(data["accelerator"], accel)
            self.assertEqual(data["receiver"], previous["before"]["receiver"])
            self.assertEqual([r["case"] for r in data["runs"]], list(trial.CASES))
            for row in data["runs"]:
                self.assertEqual(row["generation"], 15)
                self.assertEqual(row["sha256"], previous["build"]["sha256"])
                self.assertEqual(row["retries"], 0)
                self.assertTrue(trial.passed(row))
                for name in ("first", "substitute", "replacement"):
                    changed = deepcopy(row)
                    changed[name]["trace"].append("put 1")
                    self.assertFalse(trial.passed(changed))
                for field, value in [
                    ("slot", 2),
                    ("contents_match", False),
                    ("pixels", []),
                    ("files", row["files"] + 1),
                ]:
                    self.assertFalse(trial.passed({**row, field: value}))


if __name__ == "__main__":
    unittest.main()
