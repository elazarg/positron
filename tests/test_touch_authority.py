"""Check signing scope measurements and their failure controls without hardware."""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from bench import touch_authority as scope
from tools import live_x86

RESULTS = Path(__file__).resolve().parents[1] / "bench/results/x86-touch"


def read(name):
    return json.loads((RESULTS / (name + ".json")).read_text())


class PublishedAuthority(unittest.TestCase):
    def test_replay_and_key_change_on_the_same_receiver(self):
        # Resolve expected runtime digests from the previous physical runs.
        updates = read("predator")["updates"]
        digests = {
            1: bytes(32).hex(),
            6: next(u["body_sha256"] for u in updates if u["generation"] == 6),
            10: read("physical10")["build"]["sha256"],
        }
        conditions = (
            ("A", ["ble:A6", "ble:A10", "ble:A10", "ble:A6", "usb:A6"]),
            ("A", ["ble:A6"]),
            ("A", ["usb:A6"]),
            ("B", ["ble:A6", "usb:A6", "ble:B6"]),
        )
        all_keys = set()
        for accel in ("tcg", "kvm"):
            data = read(f"authority-{accel}")
            self.assertEqual(data["accel"], accel)
            self.assertEqual(data["receiver"], scope.receiver.RECEIVER)
            self.assertEqual(
                data["efi_sha256"], read("manifest")["media"]["efi_sha256"]
            )
            self.assertEqual(data["headers"]["A6"], data["headers"]["B6"])
            for label, header in data["headers"].items():
                magic, version, _, _, _, digest = live_x86.HEADER.unpack(
                    bytes.fromhex(header)
                )
                self.assertEqual(magic, b"POSLIVE1")
                self.assertEqual(version, int(label[1:]))
                self.assertEqual(digest.hex(), digests[version])
            all_keys.update(data["modulus_sha256"].values())
            packages = {}
            for boot, (key, operations) in zip(data["boots"], conditions, strict=True):
                self.assertEqual(boot["trusted"], key)
                self.assertEqual([a["operation"] for a in boot["attempts"]], operations)
                current, media = 1, 0
                self.assertEqual(boot["initial"]["generation"], current)
                for step in boot["attempts"]:
                    path, label = step["operation"].split(":")
                    fingerprint = step["signed_sha256"]
                    self.assertEqual(
                        packages.setdefault(label, fingerprint), fingerprint
                    )
                    version = int(label[1:])
                    accepted = label[0] == key and version > current
                    self.assertIs(step["accepted"], accepted)
                    if accepted:
                        current = version
                    if path == "usb":
                        media = 12 if accepted else 11
                    self.assertEqual(
                        step["after"],
                        {
                            "generation": current,
                            "digest": digests[current],
                            "media": media,
                            "trial": 0,
                            "staged": 0,
                            "enabled": 1,
                        },
                    )
            self.assertEqual(len(set(packages.values())), 3)
        self.assertEqual(len(all_keys), 4)


class RejectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_generation_reaches_receiver_and_rejection_preserves_runtime(
        self,
    ):
        before = {"generation": 10, "staged": 0}
        staged = dict(before, staged=128)
        op = SimpleNamespace(
            state=SimpleNamespace(next=4, rejected=True),
            request=AsyncMock(side_effect=[None, ValueError(), None]),
        )
        blob = bytes(128)
        with patch.object(scope.touch, "revision", side_effect=[staged, staged]):
            self.assertFalse(await scope.bluetooth(op, blob, before))
        self.assertEqual(
            op.request.await_args_list,
            [
                call(13, 0, blob),
                call(13, 65535),
                call(13, 65533),
            ],
        )

    async def test_failed_authentication_is_not_receiver_rejection(self):
        op = SimpleNamespace(
            state=SimpleNamespace(next=4, rejected=False),
            request=AsyncMock(side_effect=[None, ValueError("Unauthenticated")]),
        )
        with (
            patch.object(scope.touch, "revision", return_value={"staged": 128}),
            self.assertRaisesRegex(ValueError, "Unauthenticated"),
        ):
            await scope.bluetooth(op, bytes(128), {"staged": 0})
        self.assertEqual(op.request.await_count, 2)
