"""The optional live check may vary one read. It may never repeat the write."""

import errno
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from bench.portable_keep.service import Frame, Service
from bench.readback import audit, linux, revision, score, study, workshop
from bench.reflex_lab import guest
from harness.verbs.api import RigClosed
from harness.worlds import portable


class Option(unittest.TestCase):
    def test_requires_explicit_folder_and_flag(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            portable.main(["--require-storage-read"])
        self.assertEqual(error.exception.code, 2)
        with (
            patch.object(portable, "firmware"),
            patch("bench.portable_keep.preview.run", return_value=0) as run,
        ):
            for argv in ([], ["--require-storage-read"]):
                self.assertEqual(portable.main(["--keep-in", "folder", *argv]), 0)
                self.assertEqual(run.call_args.args[-1], Path("folder"))
                self.assertEqual(run.call_args.kwargs, {"storage_read": bool(argv)})

    def test_declared_alignment_does_not_declare_a_charge(self):
        self.assertEqual(revision.candidates(0, 0), audit.ALL)
        for i in range(4):
            self.assertEqual(audit.models(revision.candidates(4, 512 << i)), [i, i + 4])
        for alignment in [(0, 512), (4, 0), (4, 8192), (4, 1536), (3, 512)]:
            with self.assertRaises(ValueError):
                revision.candidates(*alignment)

    def test_metadata_fd_and_read_worker_loss(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(
                revision.CheckedFolder(Path(tmp), Mock(side_effect=RigClosed()), None)
            ) as folder,
        ):
            peer = Service(folder)
            peer.reply(Frame(b"Q", peer.binding))
            write = Frame(b"W", peer.binding, data=b"sun")
            self.assertEqual(peer.reply(write).op, b"A")

            def stat_only(args, *, stdin, timeout):
                with self.assertRaises(OSError) as exc:
                    os.read(stdin, 3)
                self.assertEqual(exc.exception.errno, errno.EBADF)
                return b"4 512\n"

            read = Frame(b"R", peer.binding, number=1)
            with patch(
                "bench.readback.linux.subprocess.check_output", side_effect=stat_only
            ):
                self.assertEqual(peer.reply(read).op, b"N")
            self.assertIsNone(folder.prior)
            folder.fresh.assert_called_once()
            folder.fresh.retire.assert_called_once()
            folder.fresh.reset_mock()
            with patch(
                "bench.readback.linux.declared",
                side_effect=subprocess.TimeoutExpired("helper", 2),
            ):
                self.assertEqual(peer.reply(read).op, b"N")
            folder.fresh.retire.assert_not_called()
            self.assertEqual(peer.reply(write).op, b"X")
            self.assertEqual(os.listdir(folder.fd), [folder.filename(1)])


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(
    guest.GATE.exists() and guest.IMAGE.exists() and shutil.which("cargo"),
    "Build gate and reflex-lab first",
)
class Revision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.binary = linux.alignment(cls.work)
        fresh, _ = cls.enterClassContext(workshop.workshop(cls.work))
        cls.fresh = staticmethod(fresh)

    def test_models_and_replay(self):
        rows = study.live_models(self.fresh)
        score.validate_live_models(rows)
        useful = [r for r in rows if r["model"] < 4]
        self.assertEqual(sum(len(r["attempts"][0]["reads"]) for r in useful), 56)
        self.assertTrue(all(len(r["attempts"][1]["reads"]) == 1 for r in useful))
        rows[0]["attempts"][0]["reads"][0]["charged"] = 0
        with self.assertRaises(ValueError):
            score.validate_live_models(rows)

    def test_retry_only_on_a_rejected_span(self):
        for sample in [
            linux.Sample(b"sun", None),
            linux.Sample(b"sun", 0),
            linux.Sample(b"sun", 1024),
            linux.Sample(b"su", 512),
            linux.Sample(error=errno.EIO),
            linux.Sample(error=errno.EOPNOTSUPP),
        ]:
            by_size = Mock(return_value=sample)
            with self.assertRaises(OSError):
                revision.read(self.fresh, 3, audit.ALL, by_size, [])
            by_size.assert_called_once_with(512)
        with self.assertRaises(OSError):
            refused = Mock(return_value=linux.Sample(error=errno.EINVAL))
            revision.read(self.fresh, 3, revision.candidates(4, 512), refused, [])
        refused.assert_called_once_with(512)

    def test_uncertain_result_always_discards_the_shortcut(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(study.Recorded(Path(tmp), self.fresh, self.binary)) as folder,
            patch("bench.readback.linux.declared", return_value=(0, 0)) as declaration,
            patch("bench.readback.linux.calibration", side_effect=AssertionError),
        ):
            # A stricter store rejects two small commands. Only the observed
            # outcome chooses the next branch. The next worker starts at 2048.
            peer = Service(folder)
            peer.reply(Frame(b"Q", peer.binding))
            peer.reply(Frame(b"W", peer.binding, data=b"sun"))

            def strict_read(number, span):
                self.assertEqual(number, 1)
                if span % 2048:
                    return linux.Sample(error=errno.EINVAL)
                return linux.Sample(b"sun", span)

            folder._read = Mock(side_effect=strict_read)
            reads = [Frame(b"R", peer.binding, number=i + 1) for i in range(4)]
            for r in reads[:2]:
                self.assertEqual(peer.reply(r).data, b"sun")
            self.assertEqual(len(folder.attempts[0]["reads"]), 3)
            self.assertEqual(len(folder.attempts[1]["reads"]), 1)
            self.assertEqual(folder.prior, 4)
            folder._read = Mock(return_value=linux.Sample(b"sun", 0))
            self.assertEqual(peer.reply(reads[2]).op, b"N")
            self.assertIsNone(folder.prior)
            folder._read = Mock(return_value=linux.Sample(b"sun", 512))
            self.assertEqual(peer.reply(reads[3]).op, b"D")
            self.assertEqual(folder.prior, 1)
            self.assertEqual(folder.puts, [1])
            self.assertEqual(declaration.call_count, 2)
            score.replay_live(folder.attempts, 3)
            folder.attempts[-1]["source"] = "retained"
            with self.assertRaises(ValueError):
                score.replay_live(folder.attempts, 3)

    def test_linux_revision_never_needs_a_scratch_write(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(
                revision.CheckedFolder(Path(tmp), self.fresh, self.binary)
            ) as folder,
            patch("bench.readback.linux.calibration", side_effect=AssertionError),
        ):
            peer = Service(folder)
            peer.reply(Frame(b"Q", peer.binding))
            self.assertEqual(
                peer.reply(Frame(b"W", peer.binding, data=b"sun")).op, b"A"
            )
            reply = peer.reply(Frame(b"R", peer.binding, number=1))
            # A CI host may have no storage witness. It can never be
            # substituted with an ordinary buffered read.
            self.assertIn(reply.op, (b"N", b"D"))
            self.assertEqual(os.listdir(folder.fd), [folder.filename(1)])
            self.assertEqual(reply.op == b"D", folder.last["forwarded"])
            if reply.op == b"D":
                self.assertEqual(reply.data, b"sun")
                row = folder.last["reads"][-1]
                self.assertEqual(row["requested"], row["charged"])

    def test_replace_the_whole_rv64_guest(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(study.Recorded(Path(tmp), self.fresh, self.binary)) as folder,
            patch(
                "bench.readback.linux.declared", return_value=(4, 512)
            ) as declaration,
        ):
            peer = Service(folder)
            original = self.fresh.generation
            peer.reply(Frame(b"Q", peer.binding))
            write = Frame(b"W", peer.binding, data=b"sun")
            self.assertEqual(peer.reply(write).op, b"A")

            def check(n):
                return peer.reply(Frame(b"R", peer.binding, number=n))

            sample = linux.Sample(b"sun", 512)
            folder._read = Mock(return_value=sample)
            self.assertEqual(check(1).data, b"sun")
            old = self.fresh.machine
            old.stop()
            self.assertEqual(check(2).data, b"sun")
            self.assertIsNot(self.fresh.machine, old)
            self.assertEqual(self.fresh.generation, original + 1)
            self.assertEqual(folder.last["source"], "retained")
            self.assertEqual(declaration.call_count, 1)

            def pause():
                machine = self.fresh.machine
                machine.qmp.execute("stop")
                self.assertEqual(
                    machine.qmp.execute("query-status")["status"], "paused"
                )
                self.assertTrue(machine.running)

            def interrupted_check(n, stop):
                before = self.fresh.machine
                generation = self.fresh.generation
                calls = declaration.call_count

                def interrupt(number, span):
                    stop()
                    return sample

                folder._read = Mock(side_effect=interrupt)
                response = check(n)
                self.assertEqual((response.op, response.data), (b"N", b""))
                self.assertIsNone(folder.prior)
                self.assertFalse(before.running)
                self.assertEqual(folder.last["worker_error"], "RigClosed")
                self.assertEqual(folder.last["reads"][0]["charged"], 512)
                self.assertEqual(self.fresh.generation, generation)
                folder._read = Mock(return_value=sample)
                self.assertEqual(check(n + 1).data, b"sun")
                folder._read.assert_called_once_with(1, 512)
                self.assertEqual(self.fresh.generation, generation + 1)
                self.assertEqual(declaration.call_count, calls + 1)

            interrupted_check(3, self.fresh.machine.stop)
            interrupted_check(5, pause)
            self.assertEqual(folder.puts, [1])
            self.assertEqual(peer.reply(write).op, b"X")
            score.replay_live(folder.attempts, 3)

    def test_close_unstarted_or_lost_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            with workshop.workshop(Path(tmp)) as (_, idle):
                pass
            self.assertIsNone(idle["stack_changed_bytes_from_top"])
        with tempfile.TemporaryDirectory() as tmp:
            with workshop.workshop(Path(tmp)) as (fresh, lost):
                fresh()
                fresh.machine.stop()
            self.assertIsNone(lost["stack_changed_bytes_from_top"])
