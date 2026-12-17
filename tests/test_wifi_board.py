"""Offline regression checks for the Wi-Fi bring-up trials."""

import json
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench import wifi_board as board
from bench import wifi_cache as cache
from bench import wifi_dma as dma
from bench import wifi_group as group
from bench import wifi_plan as plan
from harness import x86_ble as ble
from tools import build_x86, touch_observer


class Wifi(unittest.TestCase):
    def test_update_size_is_not_an_action_size(self):
        key = bytes(16)
        self.assertEqual(len(ble.encode(key, 1, ble.PAD_UPDATE, data=bytes(512))), 535)
        for op, n in ((12, 129), (13, 513)):
            with self.assertRaises(ValueError):
                ble.encode(key, 1, op, data=bytes(n))

    def test_unsigned_input_rejected_before_build(self):
        with self.assertRaisesRegex(ValueError, "Unexpected firmware"):
            cache.releases(None, None, bytes(cache.SIZE))

    @unittest.skipUnless(
        platform.machine() == "x86_64" and shutil.which("cc"), "needs x86-64 cc"
    )
    def test_native_checks(self):
        with tempfile.TemporaryDirectory() as d:
            for source in ("wifi_board.c", "wifi_cache.c", "wifi_retire.c"):
                exe = Path(d) / "test"
                subprocess.run(
                    [
                        "cc",
                        "-O2",
                        "-I",
                        build_x86.SOURCE,
                        Path(__file__).with_name("native") / source,
                        "-o",
                        exe,
                    ],
                    check=True,
                )
                subprocess.run([exe], check=True, timeout=5)

    def test_group_identity_and_frequency(self):
        name = "p2p-" + group.STATION + "-0"
        raw = f"""phy#0
 Interface {name}
  ifindex 4
  type P2P-GO
  channel 1 (2412 MHz), width: 20 MHz
 Unnamed/non-netdev interface
  type P2P-device
 Interface {group.STATION}
  ifindex 2
  type managed
  channel 36 (5180 MHz)
"""
        groups = group.groups(raw)
        self.assertEqual(groups, {name: (4, 2412)})
        self.assertEqual(group.owner(groups, set()), (name, 4))
        for other, existing in (
            (groups, {name}),
            ({"p2p-foreign-0": (4, None)}, set()),
            ({**groups, "extra": (5, None)}, set()),
        ):
            self.assertIsNone(group.owner(other, existing))
        self.assertEqual(
            group.groups(raw.replace("channel 1 (2412 MHz)", ""))[name], (4, None)
        )

    def test_cleanup_excludes_replaced_or_live_interfaces(self):
        name = "p2p-" + group.STATION + "-0"
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(group, "NET", Path(d)),
            patch.object(group.time, "sleep"),
            patch.object(group, "cli") as cli,
            patch.object(group, "run") as run,
        ):
            dev = Path(d) / name
            dev.mkdir()
            (dev / "operstate").write_text("down")
            (dev / "ifindex").write_text("4")
            for current in ((5, None), (4, 2412), (4, None)):
                with patch.object(group, "snapshot", return_value={name: current}):
                    self.assertFalse(group.cleanup("test", (name, 4), set()))
                if current[0] != 4:
                    cli.assert_not_called()
                if current != (4, None):
                    run.assert_not_called()
            run.assert_called_once_with(group.IW, "dev", name, "del")

    def test_physical_resume(self):
        def read(name):
            return json.loads(
                (touch_observer.MANIFEST.parent / f"wifi-{name}.json").read_bytes()
            )

        seen = read("board-physical")["survey"]
        self.assertTrue(seen["sampled"] and seen["translation"] == 1)
        self.assertEqual(seen["wifi"], seen["usb"])
        self.assertGreaterEqual(seen["staging_bytes"], cache.SIZE)
        first = read("cache-first")
        rest = read("cache-physical")
        verify = read("cache-verify")
        self.assertEqual(first["matches"], rest["initial_matches"])
        self.assertEqual(first["sent"] + rest["sent"], list(range(cache.PARTS)))
        self.assertTrue(rest["whole_verified"] and verify["whole_verified"])
        self.assertFalse(verify["sent"])
        for row in (first, rest, verify):
            self.assertEqual(row["build"]["header_sha256"], cache.HEADER_SHA)
            self.assertEqual(row["sha256"], cache.wifi_probe.PREDATOR[1])
            self.assertTrue(row["restored"] and not row["nic_access"])

    def test_startup_trace(self):
        base = touch_observer.MANIFEST.parent
        actual = json.loads((base / "wifi-plan-physical.json").read_bytes())
        guest = json.loads((base / "wifi-plan-kvm.json").read_bytes())
        self.assertEqual(guest["build"], actual["build"])
        self.assertEqual(actual["build"]["header_sha256"], plan.HEADER_SHA)
        self.assertLessEqual(actual["build"]["handoff_lines"], 4000)
        self.assertEqual(guest["trace_sha256"], actual["trace_sha256"])
        self.assertFalse(actual["simulated_pci"])
        self.assertTrue(actual["synthetic_completions"] and not actual["nic_writes"])
        self.assertEqual(
            (actual["transfers"], actual["payload_bytes"], actual["status"]),
            (138, 548520, 11),
        )

    def test_guest_evidence(self):
        for accel in ("kvm", "tcg"):
            for kind, header in (
                ("board", board.HEADER_SHA),
                ("dma", dma.HEADER_SHA),
                ("cache", cache.HEADER_SHA),
            ):
                path = touch_observer.MANIFEST.parent / f"wifi-{kind}-{accel}.json"
                row = json.loads(path.read_bytes())
                self.assertEqual(row["build"]["header_sha256"], header)
                self.assertLessEqual(row["build"]["handoff_lines"], 4000)
                self.assertTrue(row["restored"] and row["screen_checked"])
                if kind == "dma":
                    self.assertTrue(
                        row["usb_reconnected"] and row["write_after_rollback"]
                    )
                    self.assertEqual(row["edu"]["reason"], 5)
                    self.assertEqual(row["edu"]["source"], 0xA3)
                    self.assertEqual(row["edu"]["guard"], 1)
                    after = row["retire"]
                    self.assertEqual(after["build"]["header_sha256"], dma.RETIRE_SHA)
                    self.assertLessEqual(after["build"]["handoff_lines"], 4000)
                    self.assertEqual(after["steps"], dma.KEPT)
                    self.assertTrue(
                        after["write_into_reserved_page"]
                        and after["new_owner_data_kept"]
                        and after["usb_reconnected"]
                        and after["translation_after_reconnect"]
                    )
                elif kind == "cache":
                    self.assertEqual(row["whole_verified"], accel == "kvm")


class Trial(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_candidate_cancels(self):
        async def request(*args, **kwargs):
            if kwargs.get("offset") == 13:
                return SimpleNamespace(
                    data=struct.pack("<4I32s", 15, 1, 0, 1, bytes(32))
                )

        op = SimpleNamespace(request=AsyncMock(side_effect=request), state=object())
        with (
            patch.object(board.render, "keyboard", return_value="dashboard"),
            self.assertRaisesRegex(ValueError, "Unexpected trial"),
        ):
            await board.trial(op, bytes(520), {})
        self.assertEqual(
            [c.args[:2] for c in op.request.await_args_list if c.args],
            [(13, 0), (13, 512), (13, 65535), (13, 65533)],
        )


class Retirement(unittest.IsolatedAsyncioTestCase):
    PAGE = 0x1000

    async def run_guest(self, reports=None, effects=None):
        """A guest that behaves as recorded unless a step is overridden."""
        page = self.PAGE
        memory = {page + 8 * i: dma.VALUE for i in range(3)}
        reports = {25: dma.RESERVED, 26: dma.REUSED, 27: dma.KEPT} | (reports or {})
        effects = {
            25: {page + 24: dma.VALUE},
            26: {page + 8 * i: dma.owner(i) for i in range(512)},
            27: {0xFED90220: page, 0xFED90228: 2 << 62 | 5 << 32 | 0xA3},
        } | (effects or {})

        async def request(offset):
            memory.update(effects[offset])
            return SimpleNamespace(data=struct.pack("<14I", *reports[offset].values()))

        op = SimpleNamespace(request=request)
        with patch.object(dma.asyncio, "sleep", AsyncMock()):
            return await dma.retire(op, lambda a: memory.get(a, 0), page)

    async def test_recorded_sequence_passes(self):
        self.assertEqual(await self.run_guest(), dma.KEPT)

    async def test_rejected_sequences(self):
        page = self.PAGE
        taken = {page + 8 * i: dma.owner(i) for i in range(512)}
        fault = {0xFED90220: page, 0xFED90228: 2 << 62 | 5 << 32 | 0xA3}
        for message, change in (
            ("step 25", {"reports": {25: dma.RESERVED | {"refused": 0}}}),
            ("step 25", {"reports": {25: dma.RESERVED | {"timeout": 0}}}),
            ("No write into the reserved", {"effects": {25: {}}}),
            (
                "Reserved page was reused",
                {"effects": {25: taken | {page + 24: dma.VALUE}}},
            ),
            ("step 26", {"reports": {26: dma.REUSED | {"revoked": 1}}}),
            ("step 26", {"reports": {26: dma.REUSED | {"stale": 2}}}),
            ("New owner's data missing", {"effects": {26: {}}}),
            ("step 27", {"reports": {27: dma.KEPT | {"late": 1}}}),
            ("Late write reached", {"effects": {27: fault | {page: dma.VALUE}}}),
            ("No fault recorded", {"effects": {27: {}}}),
            ("No fault recorded", {"effects": {27: fault | {0xFED90220: page + 4096}}}),
            (
                "No fault recorded",
                {"effects": {27: fault | {0xFED90228: 2 << 62 | 0xA0}}},
            ),
        ):
            with (
                self.subTest(message=message, change=change),
                self.assertRaisesRegex(ValueError, message),
            ):
                await self.run_guest(**change)

    async def test_trial_reads_its_own_pages_before_cancelling(self):
        seen = []

        async def request(*args, **kwargs):
            seen.append(args[:2] or kwargs.get("offset"))
            if kwargs.get("offset") == 13:
                live = (13, 65535) in seen and (13, 65533) not in seen
                row = (15, 1, 0, 1) if live else (12, 0, 0, 1)
                return SimpleNamespace(data=struct.pack("<4I32s", *row, bytes(32)))

        async def collect(op):
            await op.request(offset=25)
            return "steps"

        op = SimpleNamespace(request=AsyncMock(side_effect=request), state=object())
        release = bytes(8) + (15).to_bytes(4, "little") + bytes(508)
        with patch.object(board.render, "keyboard", return_value="dashboard"):
            report, _ = await board.trial(
                op, release, {"digest": bytes(32).hex()}, collect=collect
            )
        self.assertEqual(report, "steps")
        self.assertLess(seen.index(25), seen.index((13, 65533)))
