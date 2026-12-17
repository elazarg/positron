"""The standard art must also work with the original touch boot receiver."""

import json
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bench import boot_caption as caption
from harness import ble_art


class BootCaption(unittest.IsolatedAsyncioTestCase):
    def test_no_startup_ink_under_loader_heading_or_input(self):
        pixels = ble_art.theme()
        self.assertFalse(any(x < 256 and 160 <= y < 186 for x, y in pixels))
        self.assertFalse(any(x >= 268 and 186 <= y < 314 for x, y in pixels))
        self.assertEqual(
            {(x, y): c for (x, y), c in pixels.items() if 160 <= y < 186},
            dict(caption.words(268, 168, "LOCAL PAD", ble_art.CYAN)),
        )

    def test_measured_change_only_replaces_caption(self):
        old, new = caption.artwork()
        self.assertEqual(old[: 4344 * 8], new[: 4344 * 8])
        self.assertEqual(old[4728 * 8 :], new[4464 * 8 :])
        folder = Path(__file__).resolve().parents[1] / "bench/results/x86-touch"

        def report(name):
            return json.loads((folder / f"caption-{name}.json").read_bytes())

        live = report("physical")
        for engine in ("tcg", "kvm"):
            data = report(engine)
            self.assertEqual(data["build"], live["build"])
            self.assertTrue(data["retained_after_f2"] and data["repeat_rejected"])
        self.assertEqual(live["build"]["source_art"], sha256(old).hexdigest())
        self.assertEqual(live["build"]["target_art"], sha256(new).hexdigest())
        self.assertEqual(live["restored"]["generation"], 1)
        self.assertEqual(live["heading_check"]["other_body_changes"], 0)

    async def test_no_transfer_to_changed_boot_or_running_application(self):
        op = AsyncMock()
        before = {"generation": 1, "trial": 0, "staged": 0, "enabled": 1}
        with (
            patch.object(
                caption.touch, "identify", return_value=caption.touch_observer.SOURCE
            ),
            patch.object(caption.touch, "stage") as stage,
        ):
            for other in (
                {"generation": 6},
                {"trial": 1},
                {"staged": 256},
                {"enabled": 0},
            ):
                with (
                    patch.object(
                        caption.touch, "revision", return_value=before | other
                    ),
                    self.assertRaisesRegex(ValueError, "idle generation"),
                ):
                    await caption.repair(op, b"")
            with (
                patch.object(caption.touch, "revision", return_value=before),
                patch.object(caption.touch, "sample", return_value={"mode": 4}),
                self.assertRaisesRegex(ValueError, "inactive pointer"),
            ):
                await caption.repair(op, b"")
            stage.assert_not_awaited()
            op.request.assert_not_awaited()
