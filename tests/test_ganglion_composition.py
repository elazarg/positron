"""Transfer the decision rule to a computation and a copy of its result."""

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from harness import counts
from harness.keep import Keep
from harness.workspace import Offer, Workspace
from tests.test_native_world import Memory
from tests.test_text_stats import Fake


class Composition(unittest.TestCase):
    def setUp(self):
        self.world = Workspace()
        self.addCleanup(self.world.close)
        self.stats = self.world.statistics
        self.service = Fake()
        self.stats.attach("service", self.service)
        self.service.seen.clear()
        self.external = counts.attached(self.stats)

    def request(self, draft, stores=None, sources=None):
        return Keep(
            self.world,
            draft,
            stores,
            product=counts.REPORT,
            computations=sources
            if sources is not None
            else (self.external, counts.local()),
        )

    def test_count_limits_and_unavailable_provider(self):
        self.assertEqual(self.request(b"1234567").advance(), b"7 characters\n1 lines\n")
        self.assertEqual(self.service.seen, [])
        self.assertEqual(self.request(b"123456").advance(), b"6 characters\n1 lines\n")
        self.assertEqual(self.service.seen, [b"123456"])
        self.stats.close()
        self.assertEqual(self.request(b"A").advance(), b"1 characters\n1 lines\n")
        self.assertEqual(self.service.seen, [b"123456"])

    def test_provider_replaced_after_proposal_cannot_receive_draft(self):
        job = self.request(b"A")
        proposal = job.propose()
        self.assertEqual(proposal.action.source, "service")
        other = Fake()
        self.stats.attach("service", other)
        other.seen.clear()
        job.apply(proposal)
        self.assertEqual(job.advance(), b"1 characters\n1 lines\n")
        self.assertEqual(other.seen, [])
        self.assertEqual(self.service.seen, [])

    def test_invalid_count_can_use_only_an_allowed_alternative(self):
        self.service.wrong = True
        job = self.request(b"A", sources=(self.external,))
        self.assertIsNone(job.advance())
        self.assertEqual(job.status, "waiting")
        self.assertTrue(self.service.closed)
        job.cancel()

    def test_replan_after_observing_report_size_and_keep_result(self):
        small = Memory()
        self.world.attach("tiny", small)
        job = self.request(b"A", ("tiny",))
        job.advance()
        self.assertEqual(job.status, "waiting")
        self.assertEqual(small.rows, [])
        self.assertEqual(self.service.seen, [b"A"])
        self.stats.close()
        small.probe = lambda: Offer(len(small.rows), 128, 1, "new limit")
        self.assertEqual(job.advance().data, b"1 characters\n1 lines\n")
        self.assertEqual(small.rows, [b"1 characters\n1 lines\n"])
        self.assertEqual(self.service.seen, [b"A"])

    def test_existing_report_on_full_store(self):
        store = Memory()
        store.rows = [b"old", b"2 characters\n1 lines\n"]
        self.world.attach("reports", store)
        job = self.request("€\n".encode(), ("reports",))
        self.assertEqual(job.advance().revision, 2)
        self.assertEqual(len(store.rows), 2)

    def test_ambiguous_or_reserved_outputs_rejected(self):
        for product in ("attempt/F", "copy", ""):
            with self.subTest(product=product), self.assertRaises(ValueError):
                Keep(self.world, b"A", None, product=product)
        with self.assertRaises(ValueError):
            self.request(b"A", sources=(self.external, self.external))
        with self.assertRaises(ValueError):
            self.request(b"A", sources=(replace(self.external, product="draft"),))
        self.assertIsNone(self.world.deferred)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux folder exercise")
    def test_reproduce_comparison(self):
        from bench import compose_workspace

        path = compose_workspace.ROOT / "bench/results/workspace/compose.json"
        with tempfile.TemporaryDirectory() as tmp:
            measured = compose_workspace.run(Path(tmp))
        self.assertEqual(measured, json.loads(path.read_text()))
        self.assertEqual([row["writes"] for row in measured["cases"]], [0, 1, 1, 1])
        lost = measured["cases"][-1]
        self.assertEqual(
            [d["source"] for d in lost["decisions"]],
            ["service", "local", "reports", "reports"],
        )
