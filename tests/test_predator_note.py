"""Offline checks of the physical notebook controller. No live operator or keys."""

import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench import predator_note as trial
from bench.operator import note_target as target
from bench.operator.note_folder import ObservedFolder
from harness.cockpit import state
from tools.touch_observer import GEN13_SHA, PRELOAD_SOURCE

ARCHIVE = Path(__file__).resolve().parents[1] / "bench/results/workspace"


class Preflight(unittest.IsolatedAsyncioTestCase):
    def profile(self, obj, name, value):
        mock = AsyncMock(return_value=value)
        self.enterContext(patch.object(obj, name, mock))
        return mock

    def setUp(self):
        self.op = SimpleNamespace(request=AsyncMock())
        self.version = {
            "digest": GEN13_SHA,
            "generation": 13,
            "enabled": 1,
            "staged": 0,
            "trial": 0,
        }
        self.profile(target.touch, "identify", PRELOAD_SOURCE)
        self.profile(target.touch, "active_revision", self.version)
        self.profile(target.render, "keyboard", "dashboard")
        self.profile(target.render, "status", {"received": 0})
        self.profile(target.screen, "reading", {"asleep": 0, "idle": 0})
        self.profile(target.mouse, "inspect", {"phase": 0})
        self.profile(target.render, "focus", {"pin": 2})
        self.pad = {"bus": 1, "device": 44, "ready": 1, "mode": 4, "error": 0}
        self.profile(target.touch, "sample", self.pad)
        self.descriptor = bytearray(30)
        self.descriptor[10:12] = b"\x40\0"
        self.descriptor[20:24] = bytes.fromhex("cb0641cd")
        self.op.request.return_value = SimpleNamespace(data=self.descriptor)

    async def test_preflight_only_reads(self):
        result, descriptor = await target.ready(self.op, physical=True)
        self.assertEqual(descriptor, self.descriptor)
        self.assertEqual(result["pin"], 2)
        self.assertTrue(result["touchpad_checked"])
        self.op.request.assert_awaited_once_with(offset=3)
        target.mouse.inspect.return_value = {"phase": 4}
        await target.ready(self.op, physical=True)

    async def test_other_state_does_not_start_upload(self):
        for field, value in [
            ("generation", 12),
            ("digest", "other"),
            ("enabled", 0),
            ("trial", 1),
            ("staged", 4),
        ]:
            with (
                self.subTest(field=field),
                patch.dict(self.version, {field: value}),
                self.assertRaises(ValueError),
            ):
                await target.ready(self.op, physical=True)
        for function, value in [
            (target.touch.identify, "other"),
            (target.render.keyboard, "local pad"),
            (target.render.status, {"received": 128}),
            (target.screen.reading, {"asleep": 1, "idle": 0}),
            (target.mouse.inspect, {"phase": 2}),
            (target.mouse.inspect, {"phase": 13}),
        ]:
            function.side_effect = [value]
            with self.subTest(value=value), self.assertRaises(ValueError):
                await target.ready(self.op, physical=True)
            function.side_effect = None
        self.op.request.assert_not_called()

    async def test_no_different_touchpad(self):
        for field, value in [
            ("mode", 0),
            ("bus", 0),
            ("ready", 0),
            ("device", 45),
            ("error", 1),
        ]:
            with (
                self.subTest(field=field),
                patch.dict(self.pad, {field: value}),
                self.assertRaises(ValueError),
            ):
                await target.ready(self.op, physical=True)
        self.descriptor[20] = 0
        with self.assertRaisesRegex(ValueError, "Unexpected HID"):
            await target.ready(self.op, physical=True)

    async def test_local_pad_while_uploading_aborts_before_activation(self):
        async def stage(op, image, *, before_activate):
            self.version["staged"] = len(image)
            target.render.keyboard.return_value = "local pad"
            await before_activate()
            self.fail("Activated over the private pad")

        with (
            patch.object(target, "measured", return_value=(b"head", b"body", {})),
            patch.object(target.live_x86, "sign", return_value=b"test"),
            patch.object(target.touch, "connect", stage),
            self.assertRaisesRegex(ValueError, "local pad"),
        ):
            await target.install(self.op, None, physical=False)
        self.op.request.assert_awaited_once_with(13, 65533)

    async def test_same_binding_as_dashboard(self):
        await state.bind_pad(self.op, self.descriptor, 15)
        self.assertEqual([c.args[1] for c in self.op.request.await_args_list], [8, 15])


class Cut(unittest.IsolatedAsyncioTestCase):
    async def test_cancellation_waits_for_store_before_closing(self):
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()
        finished = threading.Event()

        def probe():
            loop.call_soon_threadsafe(started.set)
            release.wait(timeout=5)
            finished.set()

        peer = trial.RevisionPeer(SimpleNamespace(probe=probe))
        attach = asyncio.create_task(peer.attach(SimpleNamespace(request=AsyncMock())))
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            attach.cancel()
            await asyncio.sleep(0)
            self.assertFalse(attach.done())
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError):
            await attach
        self.assertTrue(finished.is_set())

    async def test_real_publication_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            folder = ObservedFolder(path)
            self.addCleanup(folder.close)
            order = []

            async def down():
                order.append("down")
                self.assertEqual((path / folder.filename(1)).read_bytes(), b"temporary")

            op = SimpleNamespace(transport=SimpleNamespace(close=down))
            folder.disconnect = trial.Link(op, {}, None).during_put()
            await asyncio.to_thread(folder.probe)
            self.assertEqual(order, [])
            await asyncio.to_thread(folder.put, 1, b"temporary")
            order.append("returned")
            self.assertEqual(order, ["down", "returned"])
            self.assertTrue(folder.cut)
            self.assertEqual(folder.puts, [1])
            self.assertEqual(folder.read(1), b"temporary")

    async def test_failed_disconnect_does_not_delete_published_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = ObservedFolder(Path(tmp))
            self.addCleanup(folder.close)

            def fail():
                raise OSError("no confirmation")

            folder.disconnect = fail
            with self.assertRaisesRegex(OSError, "no confirmation"):
                await asyncio.to_thread(folder.put, 1, b"temporary")
            self.assertFalse(folder.cut)
            self.assertEqual(folder.read(1), b"temporary")
            self.assertEqual(len(list(Path(tmp).iterdir())), 1)


class RecordedTrial(unittest.TestCase):
    def test_guest_evidence(self):
        for mode in ("kvm", "tcg"):
            row = json.loads((ARCHIVE / f"peer-{mode}.json").read_bytes())
            original = json.loads((ARCHIVE / f"x86-preload-{mode}.json").read_bytes())
            self.assertEqual(row["accelerator"], mode)
            self.assertEqual(row["authority"], "disposable QEMU")
            self.assertEqual(row["before"]["receiver"], PRELOAD_SOURCE)
            self.assertEqual(row["before"]["generation"], 13)
            self.assertFalse(row["before"]["touchpad_checked"])
            self.assertEqual(row["platform"], "qemu")
            self.assertEqual(row["screen"], "QMP pixels")
            self.assertEqual(row["build"]["sha256"], original["build"]["sha256"])
            self.assertEqual(row["build"]["generation"], 15)
            self.assertEqual(row["build"]["source_revision"], target.SOURCE)
            self.assertEqual(row["retries"], 0)
            self.assertTrue(trial.passed(row))
            for change in [
                {"offline_ms": 59999},
                {"cut_before_directory_sync": False},
                {"writes": [1, 1]},
                {"reads": []},
                {"sample_reopened": False},
                {"reconnects": 1},
                {"offline_epoch_changes": 2},
                {"pin": 0},
                {"keyboard": "dashboard"},
                {"edits": 3},
            ]:
                self.assertFalse(trial.passed({**row, **change}), change)

    def test_changed_build_rejected_before_signing(self):
        with (
            patch.object(
                target.x86_note, "build", return_value=(b"", {"sha256": "different"})
            ),
            self.assertRaisesRegex(ValueError, "measured guest"),
        ):
            target.measured()
