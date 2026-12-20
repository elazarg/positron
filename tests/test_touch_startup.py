"""The Predator boot release, its readback and offline dashboard behavior."""

import json
import os
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from bench import touch_startup as startup
from harness import x86_ble as ble
from tests.git_history import require_revision
from tools import (
    build_x86,
    kloc,
    mouse_bytes,
    touch_observer,
    touch_receiver,
    touch_startup,
)

EVIDENCE = touch_observer.MANIFEST.parent / "dashboard-boot.json"


PAIRED = touch_observer.MANIFEST.parent / "dashboard-pairing.json"


class ProvisionedTests(unittest.IsolatedAsyncioTestCase):
    root = bytes(range(16))
    nonce = bytes(reversed(root))
    payload = nonce + ble.tag(root, ble.CHALLENGE + nonce)[:4]
    challenge = ble.CHALLENGE + payload
    key = ble.tag(root, b"POS1\x01" + nonce)

    async def test_only_the_public_request_allows_a_short_reply(self):
        link = ble.Bluetooth(None)
        link.client = AsyncMock()
        link.client.read_gatt_char.return_value = self.challenge
        self.assertEqual(await link._exchange(ble.CHALLENGE), self.challenge)
        link.client.write_gatt_char.assert_awaited_once_with(
            ble.CHARACTERISTIC, b"\x80POS1\x02", response=True
        )
        link.client.read_gatt_char.assert_awaited_once_with(
            ble.CHARACTERISTIC, use_cached=False
        )
        with self.assertRaises(ConnectionError):
            await link._exchange(ble.encode(self.key, 0, ble.SYNC))
        link.client.read_gatt_char.return_value = self.challenge[:-1]
        with self.assertRaises(ConnectionError):
            await link._exchange(ble.CHALLENGE)

    async def test_no_key_or_signed_request_from_a_bad_challenge(self):
        for reply in (
            b"",
            self.challenge[:-1],
            b"POS1\x01" + self.payload,
            self.challenge + b"x",
            ble.CHALLENGE + bytes(20),
        ):
            link = AsyncMock()
            link.transfer.return_value = reply
            with self.assertRaises(ValueError):
                await ble.provisioned_operator(link, self.root)
            link.transfer.assert_awaited_once_with(ble.CHALLENGE)
        self.assertIsNone(ble.challenge_key(bytes(15), self.payload))
        self.assertIsNone(ble.challenge_key(bytes(16), self.payload))

    @unittest.skipUnless(os.name == "posix", "private session files")
    async def test_only_fresh_status_saves_a_session(self):
        def reply(packet):
            if packet == ble.CHALLENGE:
                return self.challenge
            self.assertEqual(packet[:7], bytes(7))
            self.assertEqual(packet[-16:], ble.tag(self.key, b"Q" + packet[:-16]))
            body = ble.HEADER.pack(1, 0, 0, 0, 0, 0, 0, bytes(16))
            return body + ble.tag(self.key, b"R" + packet[-16:] + body)

        with tempfile.TemporaryDirectory() as tmp:
            root, saved = Path(tmp) / "root", Path(tmp) / "session"
            root.write_bytes(self.root)
            root.chmod(0o600)
            args = Mock(
                address=None, provisioned=root, save_key=saved, command=["status"]
            )
            link = AsyncMock(can_stream=False)
            with (
                patch.object(ble, "Bluetooth", return_value=link),
                patch.object(ble, "audio_key") as mic,
                patch.object(ble, "camera_key") as camera,
                patch("builtins.print"),
            ):
                stale = reply(ble.encode(self.key, 0, ble.SYNC, data=bytes(16)))
                link.transfer.side_effect = [self.challenge, stale]
                with self.assertRaisesRegex(ValueError, "Unauthenticated"):
                    await ble.main(args)
                self.assertFalse(saved.exists())
                link.close.assert_awaited_once()
                link.transfer.side_effect = reply
                await ble.main(args)
                self.assertEqual(ble.private_key(saved), self.key)
                with self.assertRaises(FileExistsError):
                    await ble.main(args)
                self.assertEqual(ble.private_key(root), self.root)
                mic.assert_not_called()
                camera.assert_not_called()


class DashboardBootTests(unittest.TestCase):
    def test_layout_has_no_stale_snapshot_or_speculative_pad(self):
        for pad in (True, False):
            layout = touch_startup.scene(pad)
            graphics, _, total = struct.unpack_from("<3H", layout)
            self.assertLess(graphics, total)
            self.assertEqual(total, len(layout) - 6)
            self.assertLessEqual(total, 5504)
            self.assertIn(b"AWAITING REPORT", layout)
            self.assertIn(b"F2 FOR RECOVERY", layout)
            self.assertNotIn(b"F2 TO PAIR", layout)
            self.assertIn(b"MAP / LOCAL BOOT", layout)
            self.assertNotIn(b" UTC", layout)
            self.assertEqual(b"TOUCHPAD IDENTIFIED" in layout, pad)
            self.assertEqual(b"NO TOUCHPAD REPORT" in layout, not pad)

    def test_original_and_current_pairing_inventories(self):
        first = "0e41949056edd0f110ca237d9118c00417059c8e"
        for rev in (
            touch_receiver.RECEIVER,
            touch_observer.GEN13_REV,
            touch_startup.PAIRED_REV,
            first,
        ):
            require_revision(self, rev)
        original = subprocess.check_output(
            ["git", "show", f"{first}:tools/mouse_bytes.py"], cwd=build_x86.ROOT
        )
        counts = touch_startup.line_inventory(preload=False)
        c_and_asm = sum(
            sum(counts[k].values()) for k in ("receiver", "driver", "runtime")
        )
        self.assertEqual(
            c_and_asm + len(original.splitlines()),
            json.loads(PAIRED.read_text())["build"]["lines"],
        )
        mouse = len(Path(mouse_bytes.__file__).read_bytes().splitlines())
        self.assertEqual(counts["total"], c_and_asm + mouse)
        self.assertLessEqual(counts["total"], kloc.BUDGETS["stage2"])

    def test_startup_budget_and_identity(self):
        build = json.loads(PAIRED.read_text())["build"]
        self.assertEqual(
            sha256(mouse_bytes.mouse_bytes()).hexdigest(),
            "b5bd6a9398f5e4cf4ae32f495f08941bf8623044b623c5df6a0b86537c4f69bf",
        )
        self.assertLessEqual(build["lines"], kloc.BUDGETS["stage2"])
        inputs = build["inputs"]
        self.assertTrue(set(touch_startup.PAIRED) <= inputs.keys())
        for name in ("layout", "with_pad"):
            self.assertEqual(
                inputs[name],
                sha256(touch_startup.scene(name == "with_pad")).hexdigest(),
            )
        self.assertEqual(build_x86.source_id(inputs), touch_observer.PAIRED_SOURCE)
        self.assertEqual(build["receiver"], touch_observer.PAIRED_SOURCE)
        original = json.loads(EVIDENCE.read_text())["build"]
        self.assertEqual(original["receiver"], touch_observer.BOOT_SOURCE)
        self.assertEqual(build_x86.source_id(original["inputs"]), original["receiver"])
        for field in ("receiver", "driver", "workspace"):
            self.assertEqual(inputs[field], original["inputs"][field])
        self.assertIn("boot_console", inputs)

    def test_provisioned_boot_without_a_pairing_window(self):
        record = json.loads(PAIRED.read_text())
        self.assertFalse(record["readback"])
        build = record["build"]
        guests = record["guests"]
        self.assertEqual([g["accelerator"] for g in guests], ["kvm", "tcg"])
        self.assertEqual(len({g["offline_panel_sha256"] for g in guests}), 1)
        for row in guests:
            self.assertEqual(row["efi_sha256"], build["efi_sha256"])
            self.assertEqual(row["receiver"], build["receiver"])
            self.assertEqual(row["digest"], touch_observer.GEN13_SHA)
            self.assertEqual(
                (row["generation"], row["trial"], row["staged"], row["frames"]),
                (13, 0, 0, 1),
            )
            self.assertEqual(row["other_public_key_generation"], 1)
            for field in (
                "bluetooth_pairing_on_map",
                "silent_after_30_seconds",
                "speaker_on_f2",
                "recovery_key_matches",
                "wrong_root_refused",
                "unprovisioned_refused",
                "local_takeover_blocked_pairing",
                "repeated_pairing_preserved_card",
                "offline_tab_round_trip",
                "local_pad_round_trip",
                "f2_pairing",
                "wifi_pin",
                "wifi_edit_survived_reconnect",
            ):
                self.assertTrue(row[field], field)

    def test_local_install_file_and_manifest_must_both_match(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(touch_startup, "OUTPUT", Path(d)),
            patch.object(startup.touch, "key_path", return_value=Path(d) / "test.pem"),
            patch.object(touch_startup, "assemble", return_value=(b"file", {"n": 1})),
            patch.object(startup.live_x86, "public", return_value=b"public"),
        ):
            path = Path(d) / startup.x86_media.PATH
            path.parent.mkdir(parents=True)
            manifest = Path(d) / "manifest.json"
            for image, n in ((b"old", 1), (b"file", 2), (b"file", 1)):
                path.write_bytes(image)
                manifest.write_text(json.dumps({"n": n}))
                if image == b"file" and n == 1:
                    self.assertEqual(
                        startup.candidate(Path(d)), (image, {"n": n}, b"public")
                    )
                else:
                    with self.assertRaisesRegex(ValueError, "differs"):
                        startup.candidate(Path(d))

    def test_signed_candidate_repeats_disposable_key_guests(self):
        signed = json.loads(PAIRED.with_name("dashboard-candidate.json").read_text())
        reference = json.loads(PAIRED.read_text())
        self.assertTrue(signed.pop("candidate_rebuilt"))
        digest = signed["build"]["efi_sha256"]
        for row in [signed["build"], *signed["guests"]]:
            self.assertEqual(row["efi_sha256"], digest)
            row["efi_sha256"] = reference["build"]["efi_sha256"]
        self.assertNotEqual(digest, reference["build"]["efi_sha256"])
        self.assertEqual(signed, reference)

    def test_both_guests_exercised_the_readback(self):
        record = json.loads(EVIDENCE.read_text())
        build, stick = record["build"], record["stick"]
        original = json.loads(touch_observer.MANIFEST.read_text())["media"][
            "efi_sha256"
        ]
        self.assertTrue(
            stick["read_only_remount"] and stick["owner_public_key_matched"]
        )
        self.assertEqual(stick["backup_sha256"], original)
        self.assertEqual(stick["efi_sha256"], build["efi_sha256"])
        guests = record["guests"]
        self.assertEqual([r["accelerator"] for r in guests], ["kvm", "tcg"])
        self.assertEqual(len({r["offline_panel_sha256"] for r in guests}), 1)
        for row in guests:
            self.assertEqual(row["efi_sha256"], stick["efi_sha256"])
            self.assertEqual(row["digest"], touch_observer.GEN13_SHA)
            self.assertEqual(
                (row["generation"], row["trial"], row["staged"], row["frames"]),
                (13, 0, 0, 1),
            )
            self.assertEqual(row["other_public_key_generation"], 1)
            for field in (
                "offline_tab_round_trip",
                "local_pad_round_trip",
                "f2_pairing",
                "wifi_pin",
                "wifi_edit_survived_reconnect",
            ):
                self.assertTrue(row[field])

    @unittest.skipUnless(
        platform.machine().lower() in ("x86_64", "amd64") and shutil.which("cc"),
        "x86 C compiler",
    )
    def test_pad_initialization_and_keyboard_fallback(self):
        native = build_x86.ROOT / "tests/native"
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            shutil.copy(build_x86.SOURCE / "touch/startup.c", work)
            shutil.copy(native / "touch_startup.c", work / "session.c")
            exe = work / "startup"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O2",
                    "-I",
                    work,
                    "-I",
                    build_x86.SOURCE,
                    native / "touch_boot.c",
                    "-o",
                    exe,
                ],
                check=True,
            )
            subprocess.run([exe], check=True)
