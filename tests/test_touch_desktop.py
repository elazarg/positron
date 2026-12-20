"""Release checks for the V13.1 dashboard, its input owners and USB readback."""

import itertools
import json
import platform
import shutil
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench import touch_inputs
from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import __main__ as cockpit
from harness.cockpit import mouse, render
from tests.test_notebook_boot import input_test
from tools import (
    build_x86,
    kloc,
    live_x86,
    mouse_bytes,
    touch_boot,
    touch_desktop,
    touch_observer,
    touch_receiver,
    touch_startup,
    usb_programs,
)

BUILD = usb_programs.DESKTOP_MANIFEST
EVIDENCE = BUILD.with_name("dashboard-desktop-usb.json")


def digest(data):
    return sha256(data).hexdigest()


def sources(work):
    touch_receiver.source_tree(work)
    touch_startup.configure(work, preload=True)
    return touch_desktop.sources(work)


class DesktopBoot(unittest.TestCase):
    @unittest.skipUnless(
        platform.machine().lower() in ("x86_64", "amd64") and shutil.which("cc"),
        "x86 C compiler",
    )
    def test_mouse_starts_without_pad_only_on_predator_after_a_complete_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            boot, _ = sources(work)
            input_test(work, generation=13, desktop=boot["touch/startup.c"])

    def test_linked_sources_catalog_and_budgets(self):
        build = json.loads(BUILD.read_bytes())
        base = json.loads(usb_programs.MANIFEST.read_bytes())
        self.assertEqual(build["base"], base["receiver"])
        self.assertEqual(build["receiver"], touch_observer.DESKTOP_SOURCE)
        self.assertEqual(build["receiver"], build_x86.source_id(build["inputs"]))
        self.assertEqual(build["runtime_sha256"], touch_observer.DESKTOP_SHA)
        self.assertEqual(
            build["mouse_sha256"], digest(mouse_bytes.mouse_bytes(logitech=True))
        )
        self.assertEqual(build["programs"], base["programs"])
        for key in ("catalog", "firmware"):
            self.assertEqual(build["inputs"][key], base["inputs"][key])
        with tempfile.TemporaryDirectory() as tmp:
            boot, app = sources(Path(tmp))
        for name, data in boot.items():
            self.assertEqual(build["inputs"][name], digest(data), name)
        self.assertEqual(
            build["runtime_sources"], {name: digest(data) for name, data in app.items()}
        )
        self.assertEqual(build["line_counts"], touch_boot.line_count(boot, app))
        self.assertEqual(build["lines"], touch_desktop.line_count()["total"])
        self.assertLessEqual(build["lines"], kloc.BUDGETS["stage2"])
        text, data = build["layout"][".text"], build["layout"][".data"]
        self.assertEqual(text["offset"], 0)
        self.assertLessEqual(text["bytes"], data["offset"])
        self.assertGreater(data["bytes"], 0)
        self.assertLessEqual(data["offset"] + data["bytes"], live_x86.BANK)

    def test_no_input_trace_in_default_scenes(self):
        inputs = json.loads(BUILD.read_bytes())["inputs"]
        for which, pad, thinkpad in (
            ("layout", False, False),
            ("with_pad", True, False),
            ("thinkpad", False, True),
        ):
            raw = touch_desktop.scene(pad, thinkpad=thinkpad)
            self.assertEqual(digest(raw), inputs[which])
            for label in (b"V13.1", b"SYSTEM STATUS", b"WIRED MOUSE"):
                self.assertIn(label, raw)
            for label in (b"POLLS", b"REPORTS", b"POINTER", b"BELIEF STATE"):
                self.assertNotIn(label, raw)
        with self.assertRaises(ValueError):
            touch_desktop.scene(True, thinkpad=True)

    def test_four_profiles_before_and_after_install(self):
        build = json.loads(BUILD.read_bytes())
        record = json.loads(EVIDENCE.read_bytes())
        self.assertTrue(record["usb"]["read_only"])
        self.assertEqual(record["usb"]["efi_sha256"], build["efi_sha256"])
        panels = {}
        for source in ("candidate", "readback"):
            expected = set(itertools.product(("Predator", "ThinkPad"), ("kvm", "tcg")))
            for run in record[source]:
                machine = run["machine"]
                expected.remove((machine, run["accelerator"]))
                self.assertEqual(run["efi_sha256"], build["efi_sha256"])
                self.assertEqual(run["receiver"], touch_observer.DESKTOP_SOURCE)
                self.assertEqual(run["digest"], touch_observer.DESKTOP_SHA)
                self.assertEqual(run["generation"], 13)
                self.assertEqual(run["other_public_key_generation"], 1)
                self.assertFalse(run["trial"] or run["staged"] or run["retries"])
                self.assertTrue(run["offline_tab_round_trip"])
                self.assertTrue(run["local_pad_round_trip"])
                self.assertTrue(run["wifi_edit_survived_reconnect"])
                self.assertEqual(run["station"]["upload_bytes"], 352)
                self.assertEqual(
                    run["cache"]["initial_matches"], 47 if machine == "Predator" else 0
                )
                panel = run["offline_panel_sha256"]
                self.assertEqual(panels.setdefault(machine, panel), panel)
            self.assertFalse(expected)


class DesktopController(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.version = {
            "generation": 13,
            "digest": touch_observer.DESKTOP_SHA,
            "staged": 0,
            "trial": 0,
            "enabled": 1,
        }

    async def test_controller_redraw_leaves_input_ownership_with_desktop(self):
        header = ble.DIAGNOSTICS.pack(
            int.from_bytes(b"PAD1", "little"),
            touch_observer.DESKTOP_SOURCE.encode(),
            bytes(16),
            *([0] * 6 + [0xAAA] + [0] * 6),
        )
        op = AsyncMock(retries=0)
        op.request.return_value.data = header
        with (
            patch.object(touch, "identify", return_value=touch_observer.DESKTOP_SOURCE),
            patch.object(touch, "revision", return_value=self.version) as revision,
            patch.object(touch, "sample", return_value={"mode": 0, "packets": 0}),
            patch.object(render, "keyboard", return_value="dashboard"),
            patch.object(render, "status", return_value={"received": 0}),
            patch.object(render, "render", return_value={}) as draw,
            patch.object(render, "focus", return_value={}),
            patch.object(render, "details", return_value={}),
            patch.object(cockpit, "inspect", return_value={"phase": 2}),
        ):
            result = await cockpit.display(op, None)
            self.assertTrue(result["state"]["desktop"])
            self.assertTrue(result["pointer_active"])
            self.assertIsNone(result["state"]["next"])
            op.request.assert_awaited_once_with(offset=1)
            revision.return_value = dict(self.version, digest=touch_observer.GEN13_SHA)
            with self.assertRaisesRegex(ValueError, "V13.1"):
                await cockpit.display(op, None)
            draw.assert_awaited_once()

    async def test_stop_preserves_the_operators_task(self):
        args = SimpleNamespace(session=None, action="stop")
        op = AsyncMock(retries=0)
        with (
            patch.object(ble, "key_session"),
            patch.object(ble, "Bluetooth", return_value=AsyncMock()),
            patch.object(ble, "Operator", return_value=op),
            patch.object(touch, "identify", return_value=touch_observer.DESKTOP_SOURCE),
            patch.object(touch, "revision", return_value=self.version),
            patch.object(mouse, "inspect", return_value={"phase": 0}),
            patch.object(render, "status", return_value={}),
            patch.object(render, "text") as update,
            patch("builtins.print"),
        ):
            await mouse.run(args)
            op.request.assert_awaited_once_with(12, 13)
            update.assert_not_awaited()

    async def test_the_public_input_check_drops_raw_values(self):
        op = AsyncMock()
        pad = dict.fromkeys(touch.FIELDS, 0)
        with (
            patch.object(touch, "sample", return_value=pad),
            patch.object(mouse, "inspect", return_value={"phase": 2}),
            patch.object(
                render,
                "details",
                return_value=dict.fromkeys(
                    (
                        "requested_mode",
                        "mode_error",
                        "precision_reports",
                        "taps",
                        "button_presses",
                        "flips",
                    ),
                    0,
                ),
            ),
            patch.object(
                render, "focus", return_value={"commits": 1, "usb_presses": 2}
            ),
            patch.object(
                render, "status", return_value=dict.fromkeys(render.METRICS, 0)
            ),
        ):
            result = await touch_inputs.sample(op)
            self.assertEqual(result["mouse"]["presses"], 2)
            self.assertTrue(
                {"x", "y", "buttons", "last_size"}.isdisjoint(result["touchpad"])
            )
            op.request.assert_not_awaited()
