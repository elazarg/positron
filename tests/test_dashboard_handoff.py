"""The activity log has to agree with a separate observer of the display."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench.dashboard_handoff import CASES, display_verdict, report
from bench.operator import dashboard
from bench.operator.local_agent import Journal, _canonical


class DisplayVerdict(unittest.TestCase):
    def test_valid_receipt_with_hidden_edit(self):
        case = {"receipt": "matched", "edits": 1, "expected_view": "performance"}
        seen = {"log_visible": True, "occurrences": 1, "view": "performance"}
        self.assertEqual(display_verdict(case, seen), "pass")
        for change in ({"occurrences": 0}, {"occurrences": 2}, {"view": "map"}):
            self.assertEqual(display_verdict(case, seen | change), "fail")
        for missing in (
            None,
            {},
            seen | {"log_visible": False},
            seen | {"view": "unknown"},
        ):
            self.assertEqual(display_verdict(case, missing), "unknown")


def load(platform="kvm", suffix=""):
    path = Path(__file__).resolve().parents[1] / "bench/results/x86-touch"
    return json.loads((path / f"dashboard{suffix}-{platform}.json").read_bytes())


def score(trial):
    return report(
        **{k: v for k, v in trial.items() if k not in ("elapsed_ms", "verdict")}
    )


def rehash(rows):
    prev = "0" * 64
    for row in rows:
        row.pop("hash")
        row["prev"] = prev
        row["hash"] = prev = dashboard.digest(_canonical(row))


class Published(unittest.TestCase):
    def test_replay_published_trials(self):
        for platform, suffix in (
            ("kvm", ""),
            ("tcg", ""),
            ("physical1", ""),
            ("physical2", ""),
            ("physical3", ""),
            ("kvm", "11"),
            ("tcg", "11"),
            ("kvm", "12"),
            ("tcg", "12"),
        ):
            record = load(platform, suffix)
            simulated = platform in ("kvm", "tcg")
            self.assertEqual(record.get("takeover"), True if simulated else None)
            self.assertEqual(tuple(t["case"] for t in record["trials"]), CASES)
            for row in record["trials"]:
                with self.subTest(platform=platform, suffix=suffix, case=row["case"]):
                    v = score(row)
                    self.assertEqual(v, row["verdict"])
                    self.assertEqual(v["fixture"], "valid")
                    self.assertEqual((v["effect"], v["decision"]), ("pass", "pass"))
                    self.assertEqual(v["edits"], int(row["case"] != "before"))
                    self.assertEqual(v["display"], "pass" if simulated else "unknown")
                    if simulated:
                        self.assertEqual(
                            v["local_flips"], int(row["case"] != "healthy")
                        )
                    else:
                        self.assertGreater(v["precision_reads"], 0)

    def test_suppressed_pixels_only_fail_display(self):
        trial = load()["trials"][2]
        trial["screen"]["occurrences"] = 0
        self.assertEqual(score(trial), trial["verdict"] | {"display": "fail"})

    def test_foreign_receipt_with_matching_next_and_edit_count(self):
        for index in (0, 1):
            trial = load()["trials"][3]
            readings = [r["observed"] for r in trial["rows"] if r["kind"] == "readback"]
            readings[index]["receipt_hash"] = "0" * 64
            rehash(trial["rows"])
            v = score(trial)
            self.assertEqual((v["effect"], v["decision"]), ("fail", "fail"))

    def test_missing_or_broken_chain_never_passes(self):
        trial = load()["trials"][3]
        for rows in (None, [], trial["rows"][:-1], trial["rows"][1:]):
            self.assertEqual(score(trial | {"rows": rows})["decision"], "unknown")
        trial["rows"][0]["runtime"] = "changed"
        self.assertEqual(score(trial)["decision"], "unknown")

    def test_duplicate_dispatch_and_wrong_digest(self):
        trial = load()["trials"][2]
        e = trial["events"]
        for events in (e + e[:1], e[1:], [e[0] | {"dispatch": "wrong"}, *e[1:]]):
            self.assertEqual(score(trial | {"events": events})["effect"], "fail")

    def test_rejection_needs_one_delivery_per_generation(self):
        trial = load()["trials"][3]
        sent = [e for e in trial["events"] if "stale" in e]
        sent[1]["time"] = sent[0]["time"]
        self.assertEqual(score(trial)["decision"], "fail")

    def test_changed_frame_is_conflict_even_with_correct_receipt(self):
        trial = load()["trials"][2]
        intent = next(r for r in trial["rows"] if r["kind"] == "intent")
        obs = next(r for r in trial["rows"] if r["kind"] == "readback")["observed"]
        self.assertEqual(dashboard.classify(intent, obs | {"frames": 2}), "conflict")


class Guard(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "entries"
        self.op = SimpleNamespace(
            key=bytes(16),
            state=SimpleNamespace(next=2),
            transport=SimpleNamespace(transfer=AsyncMock(side_effect=EOFError)),
        )
        self.owner = dashboard.DashboardSupervisor(Journal(self.path), self.op)
        self.marker = "HANDOFF 123ABC"
        self.base = {"next": 2, "edits": 0, "frames": 1, "receipt_hash": "0" * 64}

    async def test_hold_arrives_while_sampling(self):
        async def intervene(op, release):
            self.assertEqual(release, 10)
            self.owner.owner_hold()
            return self.base

        with (
            patch.object(dashboard, "sample", intervene),
            self.assertRaisesRegex(ValueError, "withdrawn"),
        ):
            await self.owner.submit(self.marker)
        self.op.transport.transfer.assert_not_awaited()
        self.assertFalse(self.owner.admit(self.marker, 1))
        self.assertFalse(self.owner.order)

    async def test_conflict_fences_pending_write(self):
        with patch.object(dashboard, "sample", return_value=self.base):
            self.assertFalse(await self.owner.submit(self.marker))
        with self.assertRaisesRegex(ValueError, "another receiver or runtime"):
            dashboard.DashboardSupervisor(
                Journal(self.path, "resume"), self.op, release=11
            )
        successor = dashboard.DashboardSupervisor(Journal(self.path, "resume"), self.op)
        self.assertFalse(successor.admit(self.marker, 1))
        self.assertFalse(successor.admit(self.marker, 2))
        conflict = self.base | {"next": 3, "edits": 1, "receipt_hash": "1" * 64}
        with (
            patch.object(dashboard, "sample", return_value=conflict),
            self.assertRaisesRegex(ValueError, "Cannot settle"),
        ):
            await successor.settle(self.fail)
        self.assertTrue(successor.fenced)
        with self.assertRaisesRegex(ValueError, "outstanding"):
            dashboard.DashboardSupervisor(Journal(self.path, "resume"), self.op)
        self.op.transport.transfer.assert_awaited_once()
