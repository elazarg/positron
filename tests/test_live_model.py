"""Verify the mediated interface and published development evidence offline."""

import hashlib
import io
import json
import lzma
import os
from pathlib import Path
import socket
import tempfile
import unittest

from bench.operator import e0_score, e3_score, live_model
from bench.operator.local_agent import GENESIS, _canonical, inspect_journal

RESULTS = Path(__file__).resolve().parents[1] / "bench" / "results"


class MediatedTests(unittest.TestCase):
    def exchange(self, command, valid=True):
        projection = b'{"cycle": 3}'
        tag = hashlib.sha256(projection).hexdigest()[:8] if valid else "wrong"
        pump, adapter = socket.socketpair()
        read, write = os.pipe()
        with pump, adapter, os.fdopen(read) as source, os.fdopen(write, "w") as printer:
            printer.write(tag + " " + command + "\n")
            printer.close()
            adapter.sendall(projection + b"\n")
            sink = io.StringIO()
            live_model.present(pump, source, sink)
            pump.shutdown(socket.SHUT_WR)
            self.assertEqual(json.loads(sink.getvalue().splitlines()[0]), {"cycle": 3})
            return adapter.recv(8193)

    def test_only_current_tag_is_forwarded(self):
        self.assertEqual(self.exchange("{}"), b"{}\n")
        self.assertEqual(self.exchange("{}", valid=False), b"")
        self.assertEqual(self.exchange("x" * 8193), b"")

    def test_rejects_held_out_incident(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "development"):
                live_model.run("e3", "worker-before-dispatch", Path(folder) / "run", "test")
            self.assertFalse((Path(folder) / "run").exists())

    def test_preserved_source_heads_and_scores(self):
        cases = [
            ("operator-e0-e1", e0_score, ("repair", "repair-repeat", "healthy")),
            ("operator-e3", e3_score, ("repair", "healthy")),
        ]
        for group, scorer, names in cases:
            for name in names:
                with self.subTest(group=group, run=name):
                    root = RESULTS / group / "mediated" / name
                    check = inspect_journal(root / "journal.jsonl")
                    self.assertEqual(check.status, "verified")
                    # Restore the original temporary socket prefix in memory.
                    previous = GENESIS
                    for row in check.records:
                        body = json.loads(json.dumps(row).replace(
                            "$TMPDIR/positron-turn-", "/tmp/positron-turn-"))
                        del body["hash"]
                        body["prev"] = previous
                        previous = hashlib.sha256(_canonical(body)).hexdigest()
                    self.assertEqual(json.loads((root / "source-head.json").read_text()),
                                     dict(count=len(check.records), hash=previous))
                    self.assertEqual(scorer.score(scorer.load(root)),
                                     json.loads((root / "score.json").read_text()))
                    bundle = lzma.decompress((root / "workers.jsonl.xz").read_bytes())
                    records = [json.loads(line) for line in bundle.splitlines()]
                    files = {r["path"]: json.loads(r["text"]) for r in records}
                    decisions = [p for p in files if "/decision-" in p]
                    self.assertTrue(decisions)
                    for path in decisions:
                        payload = files[path.replace("/decision-", "/projection-")]
                        sent = json.dumps(payload, sort_keys=True).encode()
                        self.assertEqual(files[path]["stdin_sha256"], hashlib.sha256(sent).hexdigest())
                        self.assertEqual(files[path]["arm"], "adapter")
