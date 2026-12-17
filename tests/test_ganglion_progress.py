"""Public operator messages and the generation 12 text channel."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench.operator import dashboard, progress
from harness import x86_ble as ble

OBSERVATION = {
    "v": 1,
    "seq": 1,
    "source": "Input",
    "state": "blocked",
    "now": "Mouse absent",
    "evidence": "No device on port",
    "next": "Use touchpad",
}


class Protocol(unittest.IsolatedAsyncioTestCase):
    def test_retained_text(self):
        self.assertEqual(
            progress.encode(OBSERVATION, 0),
            b"NOW MOUSE ABSENT\nNEXT USE TOUCHPAD\nDETAIL NO DEVICE ON PORT\n"
            b"LOG 00:00:00 INPUT BLOCKED / MOUSE ABSENT",
        )
        room = 128 - len(progress.encode(OBSERVATION, 0))
        exact = OBSERVATION | {"next": OBSERVATION["next"] + "a" * room}
        self.assertEqual(len(progress.encode(exact, 0)), 128)
        with self.assertRaisesRegex(ValueError, "maximum 128"):
            progress.encode(exact | {"next": exact["next"] + "!"}, 0)

    def test_one_public_observation(self):
        for change in (
            {"v": True},
            {"v": 2},
            {"seq": 1.0},
            {"seq": 0},
            {"state": "confirmed"},
            {"raw": "input"},
            {"evidence": " "},
            {"next": None},
            {"now": "bad\nNOW BAD"},
            {"source": "ø"},
            {"next": "\t"},
            {"now": "n" * 50},
            {"evidence": "e" * 45},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                progress.encode(OBSERVATION | change, 0)
        with self.assertRaises(ValueError):
            json.loads('{"v":1,"v":2}', object_pairs_hook=progress.unique)

    async def test_monitor_and_order(self):
        writer = progress.Progress()
        first = await writer.post(OBSERVATION)
        self.assertEqual(first["effect"], "monitor_only")
        for seq in (1, 3):
            with self.assertRaises(ValueError):
                await writer.post(OBSERVATION | {"seq": seq})
        second = await writer.report(
            "Wi-Fi", "passed", "INIT answered", "76 bytes", "Check stop"
        )
        self.assertEqual(second["event"]["seq"], 2)

    async def test_readback(self):
        op = SimpleNamespace(key=bytes(16), retries=0)
        before = {"next": 7, "frames": 1, "edits": 20, "receipt_hash": "old"}
        data = progress.encode(OBSERVATION, 0)
        tag = ble.encode(op.key, 7, 12, 9, data)[-16:]
        after = {
            "next": 8,
            "frames": 1,
            "edits": 21,
            "receipt_hash": dashboard.digest(tag),
        }
        for change in (
            {},
            {"next": 9},
            {"edits": 22},
            {"frames": 2},
            {"receipt_hash": "old"},
        ):
            with (
                patch.object(dashboard, "sample", side_effect=[before, after | change]),
                patch.object(
                    progress.render, "text", return_value={"ack_ms": 1.5}
                ) as send,
            ):
                if change:
                    with self.assertRaisesRegex(ValueError, "unverified"):
                        await progress.deliver(op, data)
                else:
                    self.assertEqual(
                        (await progress.deliver(op, data))["effect"], "applied"
                    )
                send.assert_awaited_once_with(op, data)

    async def test_fence_writer_during_send_and_on_lost_reply(self):
        writer = progress.Progress(object())
        started = asyncio.Event()
        release = asyncio.Event()

        async def lost(*args):
            started.set()
            await release.wait()
            raise ConnectionError("unknown")

        with patch.object(progress, "deliver", AsyncMock(side_effect=lost)) as send:
            task = asyncio.create_task(writer.post(OBSERVATION))
            await started.wait()
            with self.assertRaises(ValueError):
                await writer.post(OBSERVATION)
            release.set()
            with self.assertRaises(ConnectionError):
                await task
            for seq in (1, 2):
                with self.assertRaises(ValueError):
                    await writer.post(OBSERVATION | {"seq": seq})
            send.assert_awaited_once()


class WifiProgress(unittest.IsolatedAsyncioTestCase):
    async def test_reports_fit_and_do_not_confuse_guests_with_hardware(self):
        from bench import wifi_load

        good = {
            "platform": "physical",
            "alive": True,
            "stop_confirmed": True,
            "translation_off": True,
        }
        messages = progress.Progress()
        for row, bare, state in (
            (good, False, "passed"),
            (good | {"alive": False}, False, "failed"),
            (good | {"stop_confirmed": False}, False, "unknown"),
            (good | {"translation_off": False}, False, "unknown"),
            (good | {"stopped": True, "alive": False}, True, "passed"),
            ({"platform": "tcg"}, False, "passed"),
        ):
            result = await messages.report("Wi-Fi", *wifi_load.outcome(row, bare))
            self.assertEqual(result["event"]["state"], state)
        self.assertIn("No radio", result["event"]["evidence"])
