"""The notebook owns two foreground reports even during a background service."""

import itertools
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from bench import notebook_boot, wifi_cache
from bench.operator import note_companion as service
from bench.operator import note_image
from harness.cockpit import revisions as rev
from harness.workspace import Offer
from tests import test_notebook_boot as boot
from tools import usb_programs


class Foreground(unittest.IsolatedAsyncioTestCase):
    async def test_no_probe_of_active_program_reports(self):
        op = SimpleNamespace(request=AsyncMock())
        store = Mock()
        store.probe.return_value = Offer(0, None, 1, "", reopen=True)
        peer = rev.RevisionPeer(store, pages=note_image.reports(17))
        pending = rev.STATUS.pack(
            b"REV1", peer.folder, 1, 2, rev.Step.APPEND, rev.Phase.WAITING
        )
        op.request.side_effect = [
            SimpleNamespace(data=pending),
            SimpleNamespace(data=b"frozen"),
            None,
        ]
        request = await peer.status(op)
        self.assertEqual(await peer.serve(op, request), rev.Step.APPEND)
        self.assertEqual(
            op.request.await_args_list,
            [call(offset=11), call(offset=12), call(12, 19, request.ticket)],
        )
        store.put.assert_called_once_with(1, b"frozen")
        op.request.reset_mock()
        op.request.side_effect = [SimpleNamespace(data=bytes(12))]
        with self.assertRaisesRegex(ValueError, "notebook report"):
            await peer.resume(op)
        op.request.assert_awaited_once_with(offset=11)
        self.assertEqual(note_image.reports(16).value, (24, 25))
        with self.assertRaises(ValueError):
            note_image.reports(13)

    def setUp(self):
        self.op = SimpleNamespace(transport=SimpleNamespace(connections=1), retries=0)
        self.build = {"receiver": "guest", "generation": 17}
        self.program = SimpleNamespace(version=72, digest="program")
        self.event = {
            "v": 1,
            "seq": 1,
            "source": "Wi-Fi",
            "state": "blocked",
            "now": "No Wi-Fi device",
            "next": "N to resume note",
            "evidence": "Note via Bluetooth",
        }

    async def test_typing_defers_one_observation_and_lost_reply_stops_delivery(self):
        card = service.Card(self.op, self.build, self.program, self.event)
        self.event["now"] = "changed later"
        self.assertIn(b"NO WI-FI DEVICE", card.packet)
        with (
            patch.object(
                service.render,
                "keyboard",
                side_effect=["notebook", "local pad", "dashboard"],
            ),
            patch.object(card, "_sample", return_value={}) as sample,
            patch.object(service.progress, "edit", side_effect=TimeoutError()) as send,
        ):
            self.assertIsNone(await card.present())
            self.assertIsNone(await card.present())
            sample.assert_not_awaited()
            send.assert_not_awaited()
            with self.assertRaises(TimeoutError):
                await card.present()
            with self.assertRaisesRegex(ValueError, "already issued"):
                await card.present()
            send.assert_awaited_once()
            self.assertEqual(send.await_args.args[1], card.packet)

    async def test_same_program_required_across_wait(self):
        card = service.Card(self.op, self.build, self.program, self.event)
        with (
            patch.object(service.render, "keyboard", return_value="dashboard"),
            patch.object(service.touch, "identify", return_value="guest"),
            patch.object(service.touch, "active_revision", return_value={"trial": 0}),
            patch.object(service.progress, "edit") as send,
        ):
            self.op.state = None
            with self.assertRaisesRegex(ValueError, "Wrong companion"):
                await card.present()
            another = service.Card(self.op, self.build, self.program, self.event)
            self.op.transport.connections += 1
            with self.assertRaisesRegex(ValueError, "connection changed"):
                await another.present()
            send.assert_not_awaited()


class SharedNotebook(boot.NotebookBoot):
    archive = boot.ARCHIVE.with_name("notebook-service.json")
    generation = note_image.SHARED

    def test_service_builds(self):
        record = json.loads(self.archive.read_bytes())
        self.assertEqual(record["fixture_sources"], service.sources())
        stock = json.loads(usb_programs.MANIFEST.read_bytes())
        for name in ("firmware", "catalog"):
            self.assertEqual(record["build"]["inputs"][name], stock["inputs"][name])
        versions = {
            "board": 14,
            "cache": 15,
            "counter": 99,
            "preflight": 77,
            "resident": 72,
            "library": 76,
        }
        programs = record["programs"]
        self.assertEqual({k: p["version"] for k, p in programs.items()}, versions)
        for name, p in programs.items():
            self.assertEqual(len(bytes.fromhex(p["body_sha256"])), 32)
            self.assertGreater(p["handoff_lines"], record["build"]["lines"]["total"])
            size = p["bytes"]
            if str(p["version"]) in stock["programs"]:
                entry = stock["programs"][str(p["version"])]
                self.assertEqual(p["bytes"], usb_programs.HEADER + entry["size"])
                size = usb_programs.HEADER + entry["width"]
            self.assertEqual(p["upload_bytes"], size, name)

    def test_sessions(self):
        record = json.loads(self.archive.read_bytes())
        remaining = set(
            itertools.product(("kvm", "tcg"), ("Predator", "ThinkPad"), service.MODES)
        )
        for row in record["sessions"]:
            remaining.remove((row["accel"], row["profile"], row["mode"]))
            seeded = row["profile"] == "Predator"
            self.assertEqual(row["before"], row["after"])
            self.assertEqual(
                row["before"],
                {
                    "board": 2,
                    "matching_blocks": wifi_cache.PARTS if seeded else 0,
                    "whole_verified": seeded,
                },
            )
            self.assertEqual(row["request_pages"], [11, 12])
            self.assertEqual(row["puts"], [1])
            self.assertEqual(row["reads"], [1])
            self.assertEqual(
                row["revision_sha256"], boot.digest(notebook_boot.SAMPLE.encode())
            )
            self.assertEqual(row["draft_bytes"], len(notebook_boot.DRAFT) + 1)
            self.assertEqual(row["worker"], "B")
            self.assertEqual(row["phase"], "VERIFIED")
            self.assertEqual(row["retries"], 0)
            if row["mode"] == "counter":
                self.assertTrue(row["turns_during_typing"])
                self.assertEqual(row["actions"], 1)
                self.assertEqual(row["disconnect_stops"], 1)
                self.assertEqual(row["older_refused"], [14, 15])
            else:
                self.assertEqual(row["radio_stage"], 0)
                self.assertTrue(row["reports_with_pending_copy"])
                self.assertTrue(row["dashboard_edit_deferred"])
                self.assertEqual(row["visible_after_tab"], "NO WI-FI DEVICE")
                self.assertEqual(row["detail"], "NOTE VIA BLUETOOTH")
                self.assertEqual(row["next"], "N TO RESUME NOTE")
        self.assertFalse(remaining)
