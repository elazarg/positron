"""Protect screen sleep from a wrong receiver, expired build, or missing source."""

import struct
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from harness.cockpit import screen


def packet(*, duty=75, saved=0, asleep=0, idle=0, stage=5):
    return SimpleNamespace(
        data=struct.pack(
            "<10I",
            0x3E9B8086,
            0xA30D8086,
            stage,
            0x80000000,
            100,
            saved,
            duty,
            asleep,
            idle,
            0,
        )
    )


class Screen(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.op = SimpleNamespace(request=AsyncMock())
        self.version = {
            "trial": 0,
            "staged": 0,
            "generation": 11,
            "digest": screen.touch_observer.GEN11_SHA,
        }
        self.enterContext(
            patch.object(
                screen.touch, "identify", return_value=screen.touch_observer.SOURCE
            )
        )
        self.enterContext(
            patch.object(screen.touch, "revision", return_value=self.version)
        )

    async def test_wrong_runtime_does_not_attempt_panel_io(self):
        for changes in (
            {"trial": 1},
            {"staged": 1},
            {"generation": 10},
            {"digest": "unverified"},
        ):
            with (
                patch.object(
                    screen.touch, "revision", return_value=self.version | changes
                ),
                self.assertRaises(ValueError),
            ):
                await screen.control(self.op, "sleep")
        self.op.request.assert_not_awaited()

    async def test_new_workspace_requires_its_own_digest(self):
        self.version["generation"] = 12
        with self.assertRaises(ValueError):
            await screen.control(self.op, "status")
        self.op.request.assert_not_awaited()
        self.version["digest"] = screen.touch_observer.GEN12_SHA
        self.op.request.return_value = packet()
        self.assertEqual((await screen.control(self.op, "status"))["stage"], 5)

    async def test_probe_must_report_supported_and_illuminated(self):
        for bad in (packet(stage=4), packet(duty=0), packet(duty=101)):
            self.op.request.reset_mock()
            self.op.request.side_effect = [packet(stage=0), None, bad]
            with self.assertRaisesRegex(ValueError, "No active supported"):
                await screen.control(self.op, "sleep")
            self.assertEqual(
                self.op.request.await_args_list,
                [call(offset=21), call(12, 16, b"\1"), call(offset=21)],
            )

    async def test_sleep_wake_and_no_duplicate_sleep(self):
        dark = packet(duty=0, saved=75, asleep=1, idle=1)
        self.op.request.side_effect = [
            packet(),
            None,
            packet(),
            None,
            dark,
            dark,
            dark,
            None,
            packet(),
        ]
        self.assertEqual((await screen.control(self.op, "sleep"))["saved"], 75)
        self.assertEqual((await screen.control(self.op, "sleep"))["duty"], 0)
        self.assertEqual((await screen.control(self.op, "wake"))["duty"], 75)
        self.assertEqual(
            [c for c in self.op.request.await_args_list if c.args],
            [call(12, 16, b"\1"), call(12, 16, b"\2"), call(12, 16, b"\0")],
        )

    async def test_ack_without_effect_is_insufficient(self):
        self.op.request.side_effect = [packet(), None, packet(), None, packet()]
        with self.assertRaisesRegex(ValueError, "did not stay off"):
            await screen.control(self.op, "sleep")
