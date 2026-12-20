"""Archiving a complete or cut transcript preserves the terminal digest."""
import lzma
import tempfile
import unittest
from pathlib import Path

from bench import operator_e0, operator_e4
from bench.operator import port_trace
from harness.transcript import integrity
from harness.transcript.record import Record, sha256


class SealedPort(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.raw = self.root / "run" / "replay"
        (self.raw / "private").mkdir(parents=True)
        self.path = self.raw / "transcript.jsonl"
        first = Record(0, "note", "session", prev_sha256=integrity.ROOT).line().encode()
        second = Record(1, "note", "note", {"text": "rig closed"}, prev_sha256=sha256(first)).line().encode()
        self.path.write_bytes(first + b"\n" + second + b"\n")
        integrity.publish(integrity.seal_path(self.path), 2, sha256(second))

    def test_compressed_archives_keep_the_seal_beside_the_original_name(self):
        for name, archive, source in (("e0", operator_e0.archive, self.raw),
                                      ("e4", operator_e4.publish, self.raw.parent)):
            with self.subTest(experiment=name):
                target = self.root / name
                archive(source, target)
                with self.assertRaises(FileExistsError):
                    archive(source, target)
                path = (target / "replay" if name == "e4" else target) / self.path.name
                self.assertFalse(path.exists())
                rows, digest = port_trace.read(path)
                self.assertIsNone(port_trace.missing(rows))
                self.assertEqual(digest, port_trace.read(self.path)[1])
                Path(integrity.seal_path(path)).unlink()
                self.assertEqual(port_trace.read(path), (None, None))

    def test_changed_bytes_in_an_otherwise_complete_archive_are_not_read(self):
        path = self.root / "out" / self.path.name
        operator_e0.archive(self.raw, path.parent)
        altered = self.path.read_bytes().replace(b'"args":', b'"args": ', 1)
        path.with_name(path.name + ".xz").write_bytes(lzma.compress(altered))
        self.assertEqual(port_trace.read(path), (None, None))
