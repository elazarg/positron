"""Public operator messages and the generation 12 and 13 text channels."""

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
        before = {
            "generation": 12,
            "next": 7,
            "frames": 1,
            "edits": 20,
            "receipt_hash": "old",
        }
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
                send.assert_awaited_once_with(op, data, wifi=False)

    async def test_fence_writer_during_send_and_on_lost_reply(self):
        writer = progress.Progress(object())
        started = asyncio.Event()
        release = asyncio.Event()

        async def lost(*args, **kwargs):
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
        from bench import wifi_modes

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
            result = await messages.report("Wi-Fi", *wifi_modes.outcome(row, bare))
            self.assertEqual(result["event"]["state"], state)
        self.assertIn("No radio", result["event"]["evidence"])

    async def test_bad_card_readback_stops_writer(self):
        op = SimpleNamespace(key=bytes(16), retries=0)
        old = {"generation": 13, "next": 7, "frames": 1, "edits": 20}
        writer = progress.Progress(op)
        with (
            patch.object(dashboard, "sample", return_value=old),
            patch.object(progress.render, "text", return_value={"ack_ms": 1}) as send,
            patch.object(progress.render, "wifi_report", return_value=None),
            self.assertRaisesRegex(ValueError, "Wi-Fi card readback"),
        ):
            await writer.report(
                "Wi-Fi", "passed", "INIT OK", "Radio reset", "Check stop"
            )
        self.assertTrue(send.await_args.kwargs["wifi"])
        with self.assertRaises(ValueError):
            await writer.post(OBSERVATION)

    async def test_wifi_report_bounds_and_padding(self):
        import struct

        event = OBSERVATION | {"source": "Wi-Fi", "now": "X" * 21}
        with self.assertRaisesRegex(ValueError, "20 characters"):
            progress.encode(event, 0)
        good = struct.pack("<21s45s9s8s", b"OFFLINE", b"ALIVE", b"12:30:00", b"PAUSED")
        op = SimpleNamespace(request=AsyncMock())
        for raw in (
            b"",
            good + b"\x00",
            good[:8] + b"Z" + good[9:],
            b"X" * 83,
            b"\n" + good[1:],
        ):
            op.request.return_value = SimpleNamespace(data=raw)
            with self.assertRaises(ValueError):
                await progress.render.wifi_report(op)
        op.request.return_value = SimpleNamespace(data=good)
        self.assertEqual((await progress.render.wifi_report(op))["state"], "PAUSED")
        op.request.assert_awaited_with(offset=23)

    def test_same_dashboard_and_card_on_both_guests_and_hardware(self):
        from tools import touch_observer

        base = touch_observer.MANIFEST.parent
        physical = json.loads((base / "physical13.json").read_bytes())
        build = physical["build"]
        self.assertEqual(build["sha256"], touch_observer.GEN13_SHA)
        self.assertEqual(physical["revision"]["digest"], build["sha256"])
        self.assertFalse(
            physical["revision"]["trial"] or physical["revision"]["staged"]
        )
        self.assertEqual(physical["previous_pin"], 6)
        self.assertLessEqual(build["dashboard_handoff_lines"], 4000)
        self.assertLessEqual(build["body_bytes"], build["bank_bytes"])
        self.assertEqual(physical["mouse_phase"], 2)
        self.assertEqual(physical["pad"]["error"], 0)
        self.assertEqual(physical["retries"], 0)
        self.assertFalse(physical["screen_checked"])
        card = physical["report"]["wifi_card"]
        self.assertEqual(physical["wifi_after_reconnect"], card)
        self.assertEqual(card["now"], "OFFLINE / INIT OK")
        self.assertIn("RADIO RESET", card["evidence"])
        for mode in ("kvm", "tcg"):
            row = json.loads((base / f"card13-{mode}.json").read_bytes())
            self.assertEqual(row["build"], build)
            self.assertTrue(
                row["rollback"] and row["local_pad_refused"] and row["reconnected"]
            )
            self.assertEqual(row["malformed_rejected"], 6)
            self.assertIn("performance", row["pixels_checked"])
            self.assertIn("map", row["pixels_checked"])
            for name in ("now", "evidence", "state"):
                self.assertEqual(row["fixture"]["wifi_card"][name], card[name])
            first, last = row["wifi_load_reports"]
            self.assertEqual(first["wifi_card"]["state"], "RUNNING")
            self.assertEqual(
                last["wifi_card"]["evidence"], "NO RADIO. TRANSLATION OFF."
            )
