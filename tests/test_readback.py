"""Resident storage experiments, the permitted operations and the read boundary."""

import errno
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from bench.portable_keep.service import Frame, Service
from bench.readback import audit, linux, study, workshop
from bench.reflex_lab import guest


class Planning(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cargo"), "Rust host tests require Cargo")
    def test_rehearsal_and_mutations(self):
        subprocess.run(
            [
                "cargo",
                "test",
                "--quiet",
                "--locked",
                "--manifest-path",
                "workloads/reflex-lab/Cargo.toml",
                "--example",
                "readback",
            ],
            cwd=guest.ROOT,
            check=True,
        )

    def test_questions_depend_on_the_work(self):
        small = audit.question(audit.ALL, 3)
        large = audit.question(audit.ALL, 4096)
        self.assertEqual((small, large), (4, 8))
        partial = audit.narrow(audit.ALL, large, audit.CHARGED)
        self.assertEqual(audit.actions(partial, 4096), {4096})
        self.assertEqual(audit.actions(partial, 3), {512, 1024, 2048, 4096})
        self.assertEqual(audit.question(partial, 4096), 0)
        self.assertTrue(audit.question(partial, 3))
        self.assertFalse(audit.narrow(partial, 1, audit.QUIET))
        self.assertFalse(audit.narrow(partial, 1, audit.UNKNOWN))

    def test_refuse_before_installing_modified_bytes(self):
        port = Mock()
        code = bytearray(workshop.expected(1))
        code[0] ^= 1
        with (
            self.assertRaisesRegex(ValueError, "Unsafe read"),
            workshop.installed(port, code, 3, 1),
        ):
            self.fail("Installed a modified reflex")
        port.poke.assert_not_called()

    @patch("bench.readback.workshop.guest.withdraw")
    @patch("bench.readback.workshop.guest.callback")
    def test_adapter_checks_commands_and_results_even_if_callback_lies(
        self, call, withdraw
    ):
        port = Mock()
        code = port.peek.return_value = workshop.expected(1)
        call.side_effect = [8, 1, 1]
        with (
            self.assertRaisesRegex(ValueError, "Wrong read command"),
            workshop.installed(port, code, 3, 1),
        ):
            self.fail("Accepted an oversized request")
        with (
            self.assertRaisesRegex(ValueError, "Wrong verdict"),
            workshop.installed(port, code, 3, 1) as (_, forward),
        ):
            self.assertFalse(forward(3, -1))
            self.assertFalse(forward(3, 2**32 + 512))
            self.assertFalse(forward(65539, 512))
            forward(3, 0)
        self.assertEqual(withdraw.call_count, 2)


class Adapter(unittest.TestCase):
    def test_four_observations_are_distinct(self):
        part = linux.SAMPLE[:512]
        for result, expected in [
            (linux.Sample(part, 512), audit.CHARGED),
            (linux.Sample(part, 0), audit.QUIET),
            (linux.Sample(error=errno.EINVAL), audit.REJECT),
            (linux.Sample(error=errno.EOPNOTSUPP), audit.REJECT),
            (linux.Sample(error=errno.EIO), audit.UNKNOWN),
            (linux.Sample(part[:-1], 512), audit.UNKNOWN),
            (linux.Sample(bytes(512), 512), audit.UNKNOWN),
            (linux.Sample(part, 1024), audit.UNKNOWN),
            (linux.Sample(part, None), audit.UNKNOWN),
        ]:
            self.assertEqual(result.observation(512), expected)

    def test_probe_has_no_name_and_cannot_expand_its_read(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(linux.ReadbackFolder(Path(tmp), None)) as folder,
            linux.calibration(folder.fd) as scratch,
        ):
            self.assertFalse(os.listdir(folder.fd))
            self.assertEqual(os.pread(scratch.fileno(), 4096, 0), linux.SAMPLE)
            for blocks in [0, 3, 9, 65536]:
                with self.assertRaises(ValueError):
                    linux.probe(scratch, blocks)
            with self.assertRaises(ValueError):
                linux.transfer(scratch.fileno(), 4097)

    def test_read_is_bound_to_a_regular_file_of_known_size(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(linux.ReadbackFolder(Path(tmp), None)) as folder,
        ):
            folder.put(1, b"sun")
            file = folder.filename(1)
            (folder.path / "alias").symlink_to(file)
            os.mkfifo(folder.path / "pipe")
            for name, length in [("alias", 3), ("pipe", 3), (file, 4)]:
                with self.assertRaises((ValueError, OSError)):
                    linux.revision(folder.fd, name, length, 512, direct=False)

            def swap(fd, span):
                path = folder.path / file
                path.unlink()
                path.write_bytes(b"sun")
                return linux.Sample(b"sun", span)

            with (
                patch("bench.readback.linux.transfer", side_effect=swap),
                self.assertRaisesRegex(ValueError, "changed during read"),
            ):
                linux.revision(folder.fd, file, 3, 512, direct=False)

    def test_service_never_probes_before_confirmation_or_on_wrong_binding(self):
        fresh = Mock()
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(linux.ReadbackFolder(Path(tmp), fresh)) as folder,
        ):
            s = Service(folder)
            read = Frame(b"R", s.binding, number=1)
            self.assertEqual(s.reply(read).op, b"N")
            s.reply(Frame(b"Q", s.binding))
            write = Frame(b"W", s.binding, data=b"sun")
            self.assertEqual(s.reply(write).op, b"A")
            self.assertEqual(s.reply(Frame(b"R", 0, number=1)).op, b"X")
            fresh.assert_not_called()
            self.assertIsNone(folder.sample)
            fresh.side_effect = OSError("No worker")
            folder.prior = 1
            self.assertEqual(s.reply(read).op, b"N")
            self.assertEqual(folder.prior, audit.ALL)
            self.assertEqual(s.reply(write).op, b"X")
            self.assertEqual(folder.puts, [1])


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(
    guest.GATE.exists() and guest.IMAGE.exists() and shutil.which("cargo"),
    "Build gate and reflex-lab first",
)
class Cells(unittest.TestCase):
    def test_two_harts_recover_only_from_fresh_evidence(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            workshop.workshop(Path(tmp)) as (fresh, info),
            closing(linux.ReadbackFolder(Path(tmp) / "copy", fresh)) as folder,
        ):
            self.assertLess(info["checker"]["bytes"], 8192)
            rows = study.modeled(fresh)
            self.assertEqual(len(rows), 74)
            s = Service(folder)
            s.reply(Frame(b"Q", s.binding))
            s.reply(Frame(b"W", s.binding, data=b"sun"))
            folder._probe = lambda q: linux.Sample(linux.SAMPLE[: q * 512], q * 512)
            for n, (data, charge, op, probes) in enumerate(
                [
                    (b"sun", 512, b"D", 2),
                    (b"sun", 0, b"N", 0),
                    (b"su", 512, b"N", 2),
                    (b"sun", None, b"N", 2),
                    (b"sun", 512, b"D", 2),
                    (b"sin", 512, b"D", 0),  # Owner checks equal-length content.
                ],
                1,
            ):
                folder._read = Mock(return_value=linux.Sample(data, charge))
                reply = s.reply(Frame(b"R", s.binding, number=n))
                self.assertEqual(reply.op, op)
                self.assertEqual(reply.data, data if op == b"D" else b"")
                self.assertEqual(len(folder.attempts[-1]["calibration"]), probes)
                self.assertEqual(folder.prior, 1 if op == b"D" else audit.ALL)
