"""The removable maintenance path, without physical disks or provisioning."""

import json
import os
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench.boot_cycle import operator, physical
from harness.cockpit import render, state
from tests.git_history import require_revision
from tests.test_x86_media import loader
from tools import (
    build_x86,
    kloc,
    live_x86,
    portable,
    touch_boot,
    touch_desktop,
    touch_media,
    touch_observer,
    touch_receiver,
    touch_startup,
    usb_programs,
)
from tools.boot_cycle import build, release

RESULTS = touch_observer.MANIFEST.parent


def evidence(name):
    return json.loads((RESULTS / f"boot-cycle-{name}.json").read_text())


def measured(receiver):
    return json.loads(usb_programs.CATALOGS[receiver].read_text())


class Format(unittest.TestCase):
    def test_boundaries_and_binding(self):
        public, nonce = bytes(range(256)), bytes(range(32))
        seal = build.marker(public, nonce)
        blank = build.blank(seal)
        self.assertEqual(len(blank), build.FILE_SIZE)
        self.assertEqual(blank[:512], blank[-512:])
        self.assertFalse(any(blank[512:-512]))
        self.assertNotEqual(seal, build.marker(public, bytes(32)))
        self.assertNotEqual(seal, build.marker(bytes(256), nonce))
        self.assertEqual(build.payload(0), 4096)
        self.assertEqual(build.payload(1), build.payload(0) + build.WINDOW)
        self.assertEqual(build.payload(1) + build.WINDOW, build.FILE_SIZE - 4096)
        for slot in (-1, 2):
            with self.assertRaises(ValueError):
                build.payload(slot)
        with self.assertRaises(ValueError):
            build.marker(public[:-1], nonce)
        with self.assertRaises(ValueError):
            build.blank(bytes(512))

    def test_scoped_record(self):
        image = loader()
        with patch.object(live_x86, "sign", return_value=bytes(256)) as sign:
            record = build.record(None, image, 3, 1, build.KEEP)
            self.assertEqual(len(record), 312)
            sign.assert_called_once_with(None, record[:56])
            self.assertEqual(
                live_x86.HEADER.unpack(record[:56]),
                (b"POSBOOT1", 3, len(image), 1, build.KEEP, build.digest(image)),
            )
            for seq, slot, role in (
                (0, 0, 1),
                (2**32, 0, 1),
                (5, 2, 1),
                (1, 1, 0),
                (1, 0, 3),
            ):
                with self.assertRaises(ValueError):
                    build.record(None, image, seq, slot, role)
            with self.assertRaises(ValueError):
                build.record(None, image + b"!", 1, 1, build.TRIAL)
            self.assertEqual(sign.call_count, 1)

    def test_patches_at_edges_and_size_changes(self):
        image = bytes(range(256)) * 4
        for length in (1, 123, 124, 125, 247, 248, 249, len(image)):
            for old in (image, b"", image[: length // 2], bytes(len(image))):
                new = bytearray(image[:length])
                new[-1] ^= 3
                new[0] ^= 2
                result = bytearray(old[:length].ljust(length, b"\0"))
                for patch_data in operator.patches(old, new):
                    self.assertLessEqual(len(patch_data), 128)
                    (pos,) = struct.unpack_from("<I", patch_data)
                    self.assertLessEqual(pos + len(patch_data) - 4, length)
                    result[pos : pos + len(patch_data) - 4] = patch_data[4:]
                self.assertEqual(result, new)
        self.assertEqual(list(operator.patches(image, image)), [])

    @unittest.skipUnless(
        platform.machine().lower() in ("amd64", "x86_64") and shutil.which("cc"),
        "x86 C compiler",
    )
    def test_fat_and_firmware_models(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("boot_volume", "boot_firmware"):
                binary = Path(d) / name
                subprocess.run(
                    [
                        "cc",
                        "-std=c11",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        "-I",
                        build_x86.SOURCE,
                        "-I",
                        operator.HERE,
                        "-I",
                        build.ROOT,
                        Path(__file__).with_name("native") / f"{name}.c",
                        build_x86.SOURCE / "ble/auth.c",
                        "-o",
                        binary,
                    ],
                    check=True,
                )
                subprocess.run([binary], check=True)


class Installer(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        original = {
            touch_media.BOOT: b"original",
            touch_media.PUBLIC: bytes(256),
            "START-HERE.txt": b"original",
            "SHA256SUMS": b"original",
        }
        for name, data in (original | {touch_media.PRIVATE: bytes(range(16))}).items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.seal = build.marker(bytes(256), bytes(32))
        self.enterContext(
            patch.object(
                touch_media.x86_ble, "private_key", return_value=bytes(range(16))
            )
        )
        self.enterContext(
            patch.object(touch_media, "public_files", side_effect=original.copy)
        )
        self.enterContext(patch.object(release, "checked", return_value=b"rescue"))
        self.enterContext(
            patch.object(
                build,
                "selector",
                side_effect=lambda recovery, pub, seal: b"manager" + build.digest(seal),
            )
        )

    def test_update_file_survives_reinstall(self):
        first = release.install(self.root, self.seal)
        path = self.root / build.UPDATE
        with path.open("r+b") as f:
            f.seek(1024)
            f.write(b"active record")
        before = path.read_bytes()
        with patch.object(touch_media, "replace") as replace:
            self.assertEqual(release.install(self.root, self.seal), first)
            replace.assert_not_called()
        self.assertEqual(path.read_bytes(), before)
        self.assertNotIn(build.UPDATE, (self.root / "SHA256SUMS").read_text())
        self.assertEqual(
            (self.root / touch_media.PRIVATE).read_bytes(), bytes(range(16))
        )

    def test_stopped_install_resumes_with_original_still_bootable(self):
        replace = os.replace

        def interrupt(src, dst):
            if dst == self.root / touch_media.BOOT:
                raise OSError("interrupted")
            replace(src, dst)

        with (
            patch.object(touch_media.os, "replace", side_effect=interrupt),
            self.assertRaises(OSError),
        ):
            release.install(self.root, self.seal)
        self.assertEqual((self.root / touch_media.BOOT).read_bytes(), b"original")
        self.assertTrue(release.install(self.root, self.seal)["markers_match"])

    def test_arena_readback_error_prevents_switching_entry(self):
        readback = touch_media.readback

        def mismatch(path):
            data = readback(path)
            if path == self.root / build.UPDATE:
                return data[:4096] + b"x" + data[4097:]
            return data

        with (
            patch.object(touch_media, "readback", side_effect=mismatch),
            self.assertRaisesRegex(ValueError, "Staging readback differs"),
        ):
            release.install(self.root, self.seal)
        self.assertEqual((self.root / touch_media.BOOT).read_bytes(), b"original")
        self.assertTrue(release.install(self.root, self.seal)["markers_match"])

    def test_existing_data_or_different_medium_refused(self):
        path = self.root / build.UPDATE
        path.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            release.install(self.root, self.seal)
        self.assertEqual(path.read_bytes(), b"unrelated")
        self.assertEqual((self.root / touch_media.BOOT).read_bytes(), b"original")
        path.unlink()
        release.install(self.root, self.seal)
        with path.open("r+b") as f:
            f.seek(-512, os.SEEK_END)
            f.write(b"x")
        with self.assertRaises(ValueError):
            release.current_seal(self.root)


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_existing_release_stays_idle(self):
        op = AsyncMock()
        with (
            patch.object(release, "checked", return_value=loader()),
            self.assertRaisesRegex(ValueError, "Already running"),
        ):
            await physical.managed(
                op, None, "cycle", release.TARGET, None, 0, {"receiver": release.TARGET}
            )
        op.request.assert_not_awaited()

    async def test_corrupt_service_reply_preserves_the_first_failure(self):
        op = AsyncMock()
        prior = {"receiver": release.TARGET}
        with (
            patch.object(operator.wifi_board, "ready", return_value=prior),
            patch.object(render, "keyboard", return_value="dashboard"),
            patch.object(operator, "program", return_value=(bytes(312), {})),
            patch.object(operator.mouse, "inspect", return_value={"phase": 0}),
            patch.object(
                operator.touch,
                "active_revision",
                side_effect=[ValueError("activation unknown"), OSError("disconnected")],
            ),
            self.assertRaisesRegex(ValueError, "activation unknown") as failure,
        ):
            async with operator.maintenance(op, None):
                self.fail("unverified activation")
        self.assertIn("cleanup unverified", failure.exception.__notes__[0])

    def test_firmware_and_receiver_must_both_agree_on_return(self):
        image = loader()
        boot = evidence("physical")["cycle"]["returned"]["boot"]
        state = boot | {"sha256": build.digest(image).hex()}
        physical.validate(state, image, state, False)
        for change in (
            {"selected": 1},
            {"expected_port": 9},
            {"disk_blocks": 0},
            {"reboot_blocked": 5},
        ):
            with self.assertRaises((RuntimeError, ValueError)):
                physical.validate(state | change, image, state, False)

    async def test_selected_destination_required_before_restart(self):
        op = AsyncMock()
        job = operator.Maintenance(op, None, {})
        job.status = AsyncMock(
            return_value={"phase": operator.READY, "reboot_blocked": 5}
        )
        with self.assertRaisesRegex(RuntimeError, "BootNext"):
            await job.select()
        with self.assertRaisesRegex(ValueError, "Select"):
            await job.reboot()
        op.request.assert_not_awaited()
        self.assertFalse(job.restarting)

    async def test_acknowledgement_and_digest_required(self):
        job = operator.Maintenance(AsyncMock(), None, {})
        ready = {"phase": operator.READY, "sha256": "42" * 32, "reboot_blocked": 0}
        job.status = AsyncMock(return_value=ready)
        with self.assertRaisesRegex(ValueError, "not verified"):
            await job.select()
        job.op.request.assert_awaited_once_with(
            12, operator.SELECT_USB, bytes.fromhex(ready["sha256"])
        )
        selected = ready | {"phase": operator.SELECTED, "selected": 1}
        job.status = AsyncMock(return_value=selected)
        with self.assertRaisesRegex(ValueError, "acknowledgement"):
            await job.reboot()
        self.assertFalse(job.restarting)
        job.status.side_effect = (selected, {"phase": operator.RESTARTING})
        await job.reboot()
        self.assertTrue(job.restarting)

    async def test_reboot_after_update_or_consumed_trial(self):
        job = operator.Maintenance(AsyncMock(), None, {})
        before = {
            "phase": operator.READY,
            "seq_a": 0,
            "seq_b": 0,
            "kind_a": 0,
            "kind_b": 0,
        }
        a, b = bytes([1]) * 32, bytes([2]) * 32
        job.op.request.return_value.data = a + b
        job.status = AsyncMock(return_value=before)
        self.assertEqual((await job.next_boot(b"base"))["slot"], 2)
        before.update(seq_a=1, kind_a=build.KEEP)
        self.assertEqual((await job.next_boot(b"base"))["sha256"], a.hex())
        before.update(seq_b=2, kind_b=build.TRIAL)
        self.assertEqual(
            await job.next_boot(b"base"),
            {"slot": 1, "sequence": 2, "kind": build.TRIAL, "sha256": b.hex()},
        )
        before.update(seq_b=1)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            await job.next_boot(b"base")

    async def test_same_boot_cannot_confirm_a_restart(self):
        previous = SimpleNamespace(key=bytes(16))

        @asynccontextmanager
        async def unchanged():
            yield previous

        with (
            patch.object(physical, "predator", unchanged),
            self.assertRaisesRegex(ValueError, "previous boot"),
        ):
            async with physical.reconnect(previous):
                self.fail("reentered an unchanged boot")

    async def test_no_replay_after_delivery_error(self):
        count = 0

        @asynccontextmanager
        async def link():
            nonlocal count
            count += 1
            if count == 1:
                raise OSError("discover again")
            yield SimpleNamespace(key=bytes(range(16)))

        with (
            patch.object(physical, "predator", link),
            patch.object(physical.asyncio, "sleep"),
            self.assertRaisesRegex(OSError, "uncertain"),
        ):
            async with physical.reconnect(SimpleNamespace(key=bytes(16))):
                raise OSError("uncertain")
        self.assertEqual(count, 2)

    async def test_countdown_only_follows_verified_selection(self):
        job = AsyncMock()
        selected = {"selected": 1}
        job.select.return_value = selected
        job.next_boot.return_value = {
            "slot": 0,
            "sequence": 4,
            "kind": build.KEEP,
            "sha256": "11" * 32,
        }
        result = {}
        op = AsyncMock()
        with (
            patch.object(release, "checked", return_value=bytes(512)),
            patch.object(physical.asyncio, "sleep"),
            patch("builtins.print"),
        ):
            await physical.restart(op, job, result, 3)
        frames = [a.args[2] for a in op.request.await_args_list]
        self.assertTrue(all(len(frame) <= 128 for frame in frames))
        self.assertEqual(
            [f.splitlines()[0] for f in frames[1:-1]],
            [f"NOW RESTART IN {i} S".encode() for i in (3, 2, 1)],
        )
        self.assertEqual(result["selection"], selected)
        self.assertTrue(result["restart_acknowledged"])
        job.reboot.assert_awaited_once_with()

    def test_all_returned_fields_must_match_the_expected_boot(self):
        expected = {"slot": 1, "kind": 1, "sequence": 3, "sha256": "ab" * 32}
        physical.check_return(expected, expected)
        for key in expected:
            with self.assertRaises(ValueError):
                physical.check_return(expected | {key: 0}, expected)


class Evidence(unittest.TestCase):
    def managed_builds(self):
        builds = touch_observer.MANAGED_BUILDS
        for receiver in (
            release.BASE,
            touch_observer.PREVIEW_SOURCE,
            release.TARGET,
            release.PORTABLE,
        ):
            self.assertIn(receiver, builds)
        return builds

    def test_managed_inputs_and_version_labels(self):
        for receiver, (version, runtime) in self.managed_builds().items():
            record = measured(receiver)
            self.assertEqual(record["receiver"], build_x86.source_id(record["inputs"]))
            self.assertEqual(record["receiver"], receiver)
            self.assertEqual(record["version"], version)
            self.assertEqual(record["generation"], 13)
            self.assertEqual(record["runtime_sha256"], runtime)
            self.assertEqual(
                record["programs"], measured(touch_observer.DESKTOP_SOURCE)["programs"]
            )
            if receiver == release.PORTABLE:
                self.assertEqual(version, portable.VERSION)
                self.assertEqual(record["lines"], 3995)
                self.assertEqual(
                    record["portable"]["efi_sha256"], record["inputs"]["portable"]
                )
                self.assertEqual(
                    build.footprint(record),
                    {
                        "dashboard": 3995,
                        "selector": 566,
                        "portable": 1422,
                        "shared": 258,
                        "distinct_boot": 5725,
                    },
                )
            else:
                self.assertEqual(record["lines"], 3955)
                self.assertEqual(
                    build.footprint(record),
                    {
                        "dashboard": 3955,
                        "selector": 566,
                        "shared": 233,
                        "distinct_boot": 4288,
                    },
                )
            self.assertLess(record["lines"], kloc.BUDGETS["stage2"])
            for name, pad, laptop in (
                ("layout", False, False),
                ("with_pad", True, False),
                ("thinkpad", False, True),
            ):
                data = touch_desktop.scene(pad, thinkpad=laptop, version=version)
                self.assertEqual(record["inputs"][name], build.digest(data).hex())
                if receiver == release.TARGET:
                    self.assertIn(b"RUNTIME  V0.13.4", data)
                    self.assertNotIn(b"V13.4", data)
                    self.assertEqual(
                        data,
                        b"".join(
                            render.template(
                                state.desktop(pad, thinkpad=laptop, version=version)
                            )
                        ),
                    )

    def test_managed_historical_sources(self):
        require_revision(self, touch_receiver.RECEIVER)
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            touch_receiver.source_tree(tmp)
            touch_startup.configure(tmp, preload=True)
            sources = {
                mode: touch_desktop.sources(tmp, managed=True, with_portable=mode)
                for mode in (False, True)
            }

        def digest(data):
            return build.digest(data).hex()

        for receiver in self.managed_builds():
            boot, app = sources[receiver == release.PORTABLE]
            record = measured(receiver)
            self.assertEqual(
                record["runtime_sources"], {k: digest(v) for k, v in app.items()}
            )
            self.assertEqual(record["line_counts"], touch_boot.line_count(boot, app))
            for name, data in boot.items():
                self.assertEqual(record["inputs"][name], digest(data))

    def test_usb_was_read_back_on_both_profiles(self):
        report = evidence("usb")
        self.assertEqual(
            report["usb"]["recovery_sha256"], measured(release.BASE)["efi_sha256"]
        )
        self.assertTrue(report["usb"]["read_only"])
        self.assertEqual(report["usb"]["arena_bytes"], build.FILE_SIZE)
        for stage in ("candidate", "readback"):
            runs = report[stage]
            self.assertEqual(len(runs), 4)
            self.assertEqual(
                {(r["accelerator"], r["profile"]) for r in runs},
                {(a, p) for a in ("kvm", "tcg") for p in ("Predator", "ThinkPad")},
            )
            for r in runs:
                self.assertTrue(r["offline_tab_round_trip"] and r["read_only"])
                self.assertEqual(r["manager_sha256"], report["usb"]["efi_sha256"])
                self.assertEqual(r["receiver"], release.BASE)
                self.assertFalse(r["retries"])

    def test_guest_restarts_roll_back_and_leave_internal_storage_intact(self):
        guests = evidence("guests")
        self.assertEqual([g["accelerator"] for g in guests], ["kvm", "tcg"])
        for g in guests:
            self.assertTrue(g["nvme_identical"])
            self.assertGreater(g["nvme_read_bytes"], 0)
            self.assertEqual(g["nvme_read_bytes_during_maintenance"], 0)
            self.assertEqual(g["nvme_write_or_discard_attempts"], 0)
            self.assertGreaterEqual(
                g["controls"].keys(),
                {
                    "bad_signature_no_writes",
                    "bad_digest_no_writes",
                    "lost_link_during_write",
                    "lost_link_during_readback",
                    "disconnect_cancelled_restart",
                },
            )
            self.assertTrue(all(g["controls"].values()))
            self.assertEqual(g["service"]["header_sha256"], operator.PROGRAM)
            self.assertEqual(
                [(b["slot"], b["kind"]) for b in g["boots"]],
                [
                    (2, 0),
                    (0, 1),
                    (2, 0),
                    (0, 1),
                    (0, 2),
                    (1, 1),
                    (0, 2),
                    (1, 1),
                    (0, 1),
                    (0, 2),
                ],
            )
            self.assertEqual(g["updates"][-2]["syncs"], 4)
            self.assertEqual(g["boots"][-1]["sequence"], 3)
            self.assertTrue(all(b["guest_reset"] for b in g["boots"][1:]))
            self.assertTrue(all(b["usb_next_verified"] for b in g["boots"][:-1]))
            targets = [b for b in g["boots"] if b["receiver"] == release.TARGET]
            self.assertTrue(targets)
            self.assertTrue(all(b["version_seen_in_pixels"] for b in targets))

    def test_recovery_images(self):
        guests = evidence("recovery")
        self.assertCountEqual([g["accelerator"] for g in guests], ["kvm", "tcg"])
        for g in guests:
            self.assertEqual(
                [b["receiver"] for b in g["boots"]],
                [release.TARGET] * 2
                + [touch_observer.PREVIEW_SOURCE] * 3
                + [release.BASE],
            )
            for b in g["boots"]:
                self.assertTrue(b["usb_unchanged"] and b["nvme_unchanged"])
                self.assertEqual(b["nvme_write_or_discard_attempts"], 0)

    def test_live_round_trip(self):
        report = evidence("physical")
        first = report["first_attempt"]
        self.assertIn("stalled", first["restart"])
        self.assertEqual(
            first["published"]["candidate_sha256"],
            measured(touch_observer.PREVIEW_SOURCE)["efi_sha256"],
        )
        for run in (report["remote_restart"], report["cycle"]):
            self.assertTrue(run["restart_acknowledged"])
            self.assertEqual(run["selection"]["selected"], 1)
            self.assertEqual(run["selection"]["usb_first"], 0)
            self.assertEqual(run["returned"]["boot"]["selected"], 0)
            self.assertEqual(run["returned"]["mouse_after"], 2)
            self.assertEqual(run["retries"] + run["returned"]["retries"], 0)
        cycle = report["cycle"]
        self.assertTrue(cycle["new_boot_challenge"])
        self.assertEqual(cycle["service"]["header_sha256"], operator.PROGRAM)
        self.assertEqual(cycle["returned"]["receiver"], release.TARGET)
        physical.check_return(cycle["returned"]["boot"], cycle["expected_boot"])
        for receipt in (cycle["receipt"], cycle["returned"]["receipt"]):
            self.assertEqual(receipt["done"], measured(release.TARGET)["efi_bytes"])
            self.assertEqual(
                receipt["candidate_sha256"], measured(release.TARGET)["efi_sha256"]
            )
            self.assertEqual(receipt["target"], 1)
            self.assertFalse(receipt["fault"])
        final = report["after_confirmation"]["boot"]
        self.assertEqual((final["kind_a"], final["kind_b"]), (build.KEEP, build.KEEP))
        self.assertGreater(final["seq_b"], final["seq_a"])
        self.assertEqual(final["writes"], 0)
