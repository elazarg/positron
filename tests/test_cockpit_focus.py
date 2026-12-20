"""Local selection, cached pixels, source changes and incomplete frames."""

import json
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bench.cockpit_focus import inspect
from harness.cockpit import render
from harness.live.font import FONT
from tools import build_x86, touch_observer


class Published(unittest.TestCase):
    def test_pointing_devices_and_one_text_edit_after_reconnect(self):
        base = touch_observer.MANIFEST.parent
        record = json.loads((base / "pointers12.json").read_bytes())
        self.assertEqual(record["digest"], touch_observer.GEN12_SHA)
        self.assertEqual(record["usb"], {"device": "046D:C077", "port": 5, "phase": 2})
        start, end = record["before"], record["after"]
        self.assertGreater(end["precision_reports"], start["precision_reports"])
        self.assertFalse(start["pad_error"] or end["pad_error"])
        self.assertEqual(start["frames"], end["frames"])
        self.assertEqual(end["edits"] - start["edits"], 1)
        self.assertEqual(record["edit"]["blocks"], 1)

    def test_same_controls_on_the_guests_and_predator(self):
        base = touch_observer.MANIFEST.parent
        physical = json.loads((base / "physical12.json").read_bytes())
        build = physical["build"]
        self.assertEqual(build["generation"], 12)
        self.assertEqual(build["sha256"], touch_observer.GEN12_SHA)
        self.assertEqual(build["source"], touch_observer.SOURCE)
        self.assertEqual(physical["revision"]["digest"], build["sha256"])
        self.assertFalse(
            physical["revision"]["trial"] or physical["revision"]["staged"]
        )
        self.assertEqual(physical["keyboard"], "dashboard")
        self.assertEqual(physical["frames"], 1)
        switches = json.loads((base / "switches12.json").read_bytes())
        start, end = switches["before"], switches["after"]
        self.assertEqual(
            (start["view"], switches["intermediate_view"], end["view"]), (0, 1, 0)
        )
        self.assertEqual(end["flips"] - start["flips"], 2)
        self.assertEqual(start["frames"], end["frames"])
        self.assertGreater(end["polls"], start["polls"])
        self.assertGreater(min(end["map_us"], end["stats_us"]), 0)
        self.assertGreater(physical["pad"]["polls"], 0)
        self.assertFalse(
            physical["pad"]["error"] or physical["precision"]["mode_error"]
        )
        for field in ("driver_handoff_lines", "dashboard_handoff_lines"):
            self.assertLessEqual(build[field], 4000)
        for engine in ("kvm", "tcg"):
            guest = json.loads((base / f"controls12-{engine}.json").read_bytes())
            self.assertEqual(guest["platform"], engine)
            self.assertEqual(guest["build"], build)
            self.assertEqual(guest["detached_requests"], 0)
            self.assertEqual(guest["frames"], 1)
            self.assertEqual(guest["partial_bytes_discarded"], 128)
            self.assertEqual(guest["rejected_actions"], 3)
            self.assertEqual(guest["pad_round_trips"], 2)
            self.assertEqual((guest["pin"], guest["held"], guest["commits"]), (2, 1, 1))
            self.assertEqual(guest["flips"], 2)
            self.assertTrue(guest["takeover"] and guest["edits_resumed"])

    def test_graphics_and_backlight_on_the_same_generation(self):
        base = touch_observer.MANIFEST.parent
        physical = json.loads((base / "physical11.json").read_bytes())
        build = physical["build"]
        self.assertEqual(build["generation"], 11)
        self.assertEqual(build["source"], touch_observer.SOURCE)
        self.assertEqual(build["sha256"], touch_observer.GEN11_SHA)
        self.assertLessEqual(build["body_bytes"], build["bank_bytes"])
        for field in ("driver_handoff_lines", "dashboard_handoff_lines"):
            self.assertLessEqual(build[field], 4000)
        self.assertFalse(physical["state"]["trial"])
        self.assertTrue(physical["pointer_active"])
        self.assertEqual(physical["display"]["mouse"]["phase"], 2)
        panel = physical["display"]["backlight"]
        reconnects = json.loads((base / "sleep11.json").read_bytes())
        self.assertEqual(len(reconnects), 3)
        for row in reconnects:
            self.assertEqual(panel, row["report"])
        self.assertEqual(panel["stage"], 5)
        self.assertEqual((panel["asleep"], panel["idle"], panel["duty"]), (1, 1, 0))
        self.assertTrue(0 < panel["saved"] <= panel["period"])
        for engine in ("kvm", "tcg"):
            with self.subTest(engine=engine):
                guest = json.loads((base / f"focus11-{engine}.json").read_bytes())
                self.assertEqual(guest["platform"], engine)
                self.assertEqual(guest["build"], build)
                self.assertGreaterEqual(guest["detached_s"], 60)
                self.assertEqual(guest["detached_requests"], 0)
                self.assertTrue(guest["takeover"] and guest["rollback"])
                self.assertTrue(guest["truncated_scene_rejected"])
                self.assertTrue(guest["new_scene_retained_pin"])
                shots = guest["observations"]
                self.assertTrue(shots["hold"]["stale"])
                self.assertEqual(shots["return"], shots["hold"])
                self.assertTrue(shots["absent"]["empty"])
                self.assertTrue(shots["clear"]["cleared"])
                self.assertFalse(shots["fresh"]["stale"])
                self.assertGreater(int(shots["fresh"]["chart"]), 0)
                self.assertEqual(shots["fresh"]["outlines"], [2])


def fixture():
    state = json.loads(
        (build_x86.ROOT / "bench/results/x86-touch/physical10.json").read_text()
    )["state"]
    glyphs = bytes(32 * 7) + b"".join(FONT[i : i + 7] for i in range(0, 96 * 8, 8))
    assert len(glyphs) == 128 * 7
    return glyphs + b"".join(render.template(state | {"generation": 13}))


class Focus(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        platform.machine() == "x86_64" and shutil.which("cc"),
        "requires native x86-64 cc",
    )
    def test_real_scene_and_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "focus"
            subprocess.run(
                [
                    "cc",
                    "-O2",
                    "-I",
                    build_x86.SOURCE,
                    Path(__file__).with_name("native") / "cockpit.c",
                    "-o",
                    exe,
                ],
                check=True,
            )
            from tools import touch_desktop

            subprocess.run(
                [exe, "--desktop"],
                input=fixture()[: 128 * 7] + touch_desktop.scene(True),
                check=True,
            )
            image = Path(tmp) / "focus.ppm"
            subprocess.run([exe, image], input=fixture(), check=True)
            observed = inspect(image.read_bytes())
            self.assertEqual(observed["view"], "map")
            self.assertEqual(observed["pin"], "2")
            self.assertEqual(observed["outlines"], [2])
            self.assertEqual(observed["title"], "CPU / DISPATCHES/S")
            self.assertEqual(int(observed["chart"]), 118000)
            self.assertFalse(observed["empty"] or observed["stale"])

    async def test_keyboard_destination_has_no_text(self):
        op = SimpleNamespace(request=AsyncMock())
        for byte, name in enumerate(("dashboard", "local pad", "notebook")):
            op.request.return_value = SimpleNamespace(data=bytes([byte, 0]))
            self.assertEqual(await render.keyboard(op), name)
            op.request.assert_called_with(offset=22)
        for malformed in (b"", b"\3\0", b"\1\1", b"\1\0text"):
            op.request.return_value = SimpleNamespace(data=malformed)
            with self.assertRaises(ValueError):
                await render.keyboard(op)

    async def test_focus_page_has_no_coordinates(self):
        ask = AsyncMock(
            return_value=SimpleNamespace(
                data=struct.pack(
                    "<11I", 8, 1, 6, 1, 100, 300, 600, 0, 0xFFFFFFFF, 0xFFFFFFFF, 20
                )
            )
        )
        op = SimpleNamespace(request=ask)
        state = await render.focus(op)
        ask.assert_awaited_once_with(offset=20)
        self.assertEqual(
            state,
            {
                "pin": 8,
                "held": 1,
                "commits": 6,
                "cancellations": 1,
                "windows": 100,
                "last_us": 300,
                "peak_us": 600,
                "over_budget": 0,
                "age_ms": None,
                "sample": None,
                "usb_presses": 20,
            },
        )
        for raw in (
            bytes(43),
            bytes(45),
            bytes([9]) + bytes(43),
            bytes(4) + bytes([2]) + bytes(39),
        ):
            ask.return_value.data = raw
            with self.assertRaises(ValueError):
                await render.focus(op)
