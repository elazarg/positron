"""Paired development startup and one-shot lab lifecycle."""

import io
import json
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bench.boot_cycle import operator, ovmf
from bench.dev_cycle import (
    attached,
    controller,
    dwell,
    guest,
    medium,
    protocol,
    refresh,
    startup,
    watch,
)
from bench.input_lab import monitor, volume
from bench.input_lab.replay import replay
from bench.input_lab.wire import FRAME, MAGIC, Frame, Trial, checksum
from bench.input_radio import monitor as radio_monitor
from bench.input_radio import run
from tools import build_x86, portable, touch_media
from tools.boot_cycle import build as slots

ROOT = build_x86.ROOT
RESULTS = ROOT / "bench/results/input-radio/v0.13.12"
CALLBACKS = RESULTS.with_name("v0.13.13")
LONG_SESSION = RESULTS.with_name("v0.13.14")


class PathMatching(unittest.TestCase):
    @unittest.skipUnless(
        platform.machine().lower() in ("amd64", "x86_64") and shutil.which("cc"),
        "x86 C compiler",
    )
    def test_map_watchdog_motion_and_redraw(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "dev_map"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O1",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    '-DPORTABLE_VERSION="INPUT LAB"',
                    "-I",
                    portable.CORE,
                    "-I",
                    portable.ADAPTER,
                    ROOT / "tests/native/dev_map.c",
                    portable.CORE / "desktop.c",
                    portable.ADAPTER / "graphics.c",
                    "-o",
                    exe,
                ],
                check=True,
            )
            subprocess.run([exe], check=True)

    @unittest.skipUnless(
        platform.machine().lower() in ("amd64", "x86_64") and shutil.which("cc"),
        "x86 C compiler",
    )
    def test_full_and_short_paths_and_changed_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("boot_firmware", "dev_route"):
                exe = Path(tmp) / name
                subprocess.run(
                    [
                        "cc",
                        "-O2",
                        "-std=c11",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        f"-DPOS_VERSION={operator.DEVELOPMENT_VERSION}",
                        "-I",
                        build_x86.SOURCE,
                        "-I",
                        operator.HERE,
                        "-I",
                        slots.ROOT,
                        Path(__file__).with_name("native") / (name + ".c"),
                        build_x86.SOURCE / "ble/auth.c",
                        "-o",
                        exe,
                    ],
                    check=True,
                )
                subprocess.run([exe], check=True)

    def test_synthetic_short_form(self):
        disk = bytearray(512)
        struct.pack_into("<I", disk, 440, 137)
        struct.pack_into("<II", disk, 454, 2048, 33000)
        path = guest.device_path(disk)
        self.assertEqual(len(path), 94)
        self.assertEqual(
            struct.unpack_from("<BBHIQQI", path), (4, 1, 42, 1, 2048, 33000, 137)
        )
        self.assertEqual(path[46:-4].decode("utf-16le"), "\\EFI\\BOOT\\BOOTX64.EFI\0")
        self.assertEqual(path[-4:], ovmf.USB_PATH[-4:])

    def test_development_requires_exact_confirmed_boot(self):
        image = b"baseline"
        state = {
            "phase": operator.READY,
            "fault": 0,
            "usb": 18,
            "expected_port": 18,
            "disk_blocks": 120126720,
            "sha256": slots.digest(image).hex(),
            "length": len(image),
            "reboot_blocked": 0,
            "selected": 0,
            "slot": 1,
            "sequence": 2,
            "kind": slots.KEEP,
            "seq_b": 2,
            "kind_b": slots.KEEP,
            "seq_a": 1,
            "kind_a": slots.KEEP,
        }
        controller.validate(state, image)
        controller.validate(state | {"seq_a": 0, "kind_a": 0}, image, returned=True)
        with self.assertRaises(ValueError):
            controller.validate(state, image, returned=True)
        with self.assertRaisesRegex(RuntimeError, "firmware entry"):
            controller.validate(state | {"reboot_blocked": 4}, image)
        for k, v in {
            "usb": 17,
            "kind_a": slots.TRIAL,
            "seq_a": 3,
            "selected": 1,
            "kind_b": 0,
            "seq_b": 3,
            "slot": 0,
            "sequence": 1,
            "kind": 1,
            "disk_blocks": 128,
            "length": 1,
            "sha256": "other",
            "fault": 1,
        }.items():
            with self.subTest(k=k), self.assertRaises(ValueError):
                controller.validate(state | {k: v}, image)


class ReceiptFrames:
    def raw(self, ack=0):
        return protocol.METADATA.pack(
            b"POSLAB01", 3, 0, 1, 512, bytes(range(32)), 42, 1, ack, 0, 0
        ).ljust(FRAME, b"\0")

    def active_map(self, ack=0, reports=130):
        raw = bytearray(self.raw(ack))
        raw[:8] = b"POSLAB02"
        raw[62:64] = bytes((1, 2))
        protocol.COUNTERS.pack_into(raw, 64, reports, 5, 64, 0)
        return bytes(raw)


class Viewer(ReceiptFrames, unittest.IsolatedAsyncioTestCase):
    async def test_map_watcher_resumes_only_reads_and_returns_to_frame_capture(self):
        live = bytearray(self.active_map())
        live[60] = 8
        closed = bytearray(live)
        struct.pack_into("<I", closed, 56, 43)
        closed[60], closed[62], closed[73] = 10, 0, 1
        replies = iter((live, live, None, live, closed))

        async def answer(op, payload, parse):
            self.assertEqual((op, payload), (protocol.IDENTIFY, b""))
            data = next(replies)
            if data is None:
                raise ConnectionError("Interrupted map read")
            return parse(bytes(data))

        link = AsyncMock()
        observer = watch.MapObserver(link, b"fixture", reconnects=1)
        first, second = AsyncMock(), AsyncMock()
        first.exchange.side_effect = second.exchange.side_effect = answer
        second.read.return_value = b"new menu"
        frame = Frame(42, 20, 0, 8, 1, 0, b"")
        reader = SimpleNamespace(
            finished=True, trial=SimpleNamespace(latest=frame), observe=Mock()
        )
        with (
            patch.object(radio_monitor.Monitor, "open", side_effect=[first, second]),
            redirect_stderr(io.StringIO()) as view,
        ):
            await observer.collect(reader)
            await observer.collect(reader)
            self.assertEqual(view.getvalue().count("Processor"), 1)
            self.assertFalse(await observer.command(frame, "reset"))
            await observer.collect(reader)
            reader.observe.assert_not_called()
            self.assertEqual(view.getvalue().count("Processor"), 2)
            await observer.collect(reader)
        reader.observe.assert_called_once_with(b"new menu")
        self.assertIn("Last map closed", view.getvalue())
        link.reconnect.assert_awaited_once()
        first.read.assert_not_awaited()
        first.command.assert_not_awaited()
        second.command.assert_not_awaited()

    async def test_watcher_rejects_a_different_trial_after_reconnecting(self):
        original = protocol.Receipt.parse(self.active_map())
        other = bytearray(self.active_map())
        other[24] ^= 1
        link = AsyncMock()
        observer = watch.MapObserver(link, b"fixture", reconnects=2)
        first, second = AsyncMock(), AsyncMock()
        first.exchange.side_effect = [original, TimeoutError()]
        second.exchange.return_value = protocol.Receipt.parse(other)
        with (
            patch.object(radio_monitor.Monitor, "open", side_effect=[first, second]),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(await observer.status(), original)
            with self.assertRaisesRegex(ValueError, "Unexpected trial"):
                await observer.status()
        link.reconnect.assert_awaited_once()
        second.read.assert_not_awaited()

    async def test_refresh_while_still_downloading_the_trace(self):
        # An operator can press R before this observer has enough pages to replay.
        active = bytearray(self.active_map())
        active[60] = 8
        closed = bytearray(active)
        struct.pack_into("<I", closed, 56, 43)
        closed[60], closed[62], closed[73] = 10, 0, 1
        menu = (MAGIC + struct.pack("<IIIBBH", 43, 20, 0, 10, 0, 0)).ljust(
            FRAME - 4, b"\0"
        )
        peer = AsyncMock()
        peer.exchange.side_effect = [
            protocol.Receipt.parse(x) for x in (active, closed)
        ]
        peer.read.return_value = menu + checksum(menu)
        observer = watch.MapObserver(AsyncMock(), b"fixture", reconnects=0)
        with (
            patch.object(radio_monitor.Monitor, "open", return_value=peer),
            redirect_stderr(io.StringIO()),
        ):
            frame = Frame.read(await observer.read())
            self.assertEqual((frame.session, frame.cue), (43, 10))
            self.assertFalse(observer.latest.on_map)
            self.assertTrue(await observer.command(frame, "2"))
        peer.command.assert_awaited_once_with(frame, "2")

    async def test_no_late_reset_when_operator_entered_the_map(self):
        active = bytearray(self.active_map())
        active[60] = 8
        waiting = bytearray(active)
        waiting[62:] = bytes(FRAME - 62)
        peer = AsyncMock()
        peer.exchange.side_effect = [
            protocol.Receipt.parse(x) for x in (waiting, active)
        ]
        observer = watch.MapObserver(AsyncMock(), b"fixture", reconnects=0)
        with (
            patch.object(radio_monitor.Monitor, "open", return_value=peer),
            redirect_stderr(io.StringIO()),
        ):
            await observer.connect()
            self.assertFalse(
                await observer.command(Frame(42, 20, 0, 8, 1, 0, b""), "reset")
            )
        peer.command.assert_not_awaited()

    @unittest.skipUnless(shutil.which("cc"), "Native replay")
    async def test_continuous_viewer_preserves_replay_and_keeps_map_out_of_trace(self):
        path = LONG_SESSION / "kvm/plug.frames"
        frames = list(monitor.recorded(path))
        final = Frame.read(frames[-1])
        receipt = bytearray(self.active_map())
        struct.pack_into("<I", receipt, 56, final.session)
        receipt[60] = final.cue
        peer = AsyncMock()
        peer.read.side_effect = frames
        peer.exchange.return_value = protocol.Receipt.parse(receipt)
        output = io.BytesIO()
        reader = monitor.Reader(output=output)
        with (
            patch.object(radio_monitor.Monitor, "open", return_value=peer),
            patch.object(
                radio_monitor.select,
                "select",
                side_effect=[([], [], []), ([1], [], [])],
            ),
            patch.object(radio_monitor.sys, "stdin", io.StringIO("quit\n")),
            redirect_stderr(io.StringIO()) as view,
            redirect_stdout(io.StringIO()),
        ):
            await radio_monitor.follow(
                AsyncMock(),
                b"fixture",
                reader,
                control=True,
                observer=watch.MapObserver,
            )
        self.assertEqual(reader.result["replay"], "matched")
        self.assertEqual(output.getvalue(), path.read_bytes())
        self.assertEqual(view.getvalue().count("Map open"), 1)
        self.assertEqual(peer.exchange.await_count, 2)
        self.assertEqual(peer.read.await_count, len(frames))
        peer.command.assert_not_awaited()


class Receipt(ReceiptFrames, unittest.IsolatedAsyncioTestCase):
    def test_map_counters_are_versioned_and_bounded(self):
        self.assertNotIn("map", protocol.Receipt.parse(self.raw()).public())
        raw = self.active_map()
        receipt = protocol.Receipt.parse(raw)
        self.assertEqual(receipt.map, protocol.MapStats(130, 5, 64, "none"))
        self.assertNotIn("session", receipt.public())
        ended = bytearray(raw)
        ended[62], ended[73] = 0, 1
        self.assertEqual(
            protocol.Receipt.parse(ended).public()["map"]["exit"], "refresh"
        )
        for pos, value in (
            (7, ord("3")),
            (62, 0),
            (64, 3),
            (68, 2),
            (72, 0),
            (72, 65),
            (73, 1),
            (73, 5),
            (74, 1),
            (FRAME - 1, 1),
        ):
            with self.subTest(pos=pos, value=value), self.assertRaises(ValueError):
                protocol.Receipt.parse(raw[:pos] + bytes([value]) + raw[pos + 1 :])

    async def test_finish_accepts_movement_but_requires_the_same_receipt_version(self):
        before = protocol.Receipt.parse(self.active_map())
        link = AsyncMock()
        link.exchange.return_value = protocol.Receipt.parse(self.active_map(1, 140))
        ack = await protocol.finish(link, before)
        self.assertEqual(ack.map.reports, 140)
        link.exchange.assert_awaited_once()
        legacy = bytearray(self.raw(1))
        legacy[62:64] = bytes((1, 2))
        link.exchange.return_value = protocol.Receipt.parse(legacy)
        with self.assertRaises(ValueError):
            await protocol.finish(link, before)

    def test_reject_wrong_role_and_malformed_responses(self):
        raw = self.raw()
        for i, v in [
            (0, 0),
            (8, 0),
            (12, 2),
            (16, 2),
            (20, 1),
            (60, 11),
            (61, 2),
            (62, 2),
            (63, 9),
            (64, 1),
        ]:
            with self.subTest(offset=i), self.assertRaises(ValueError):
                protocol.Receipt.parse(raw[:i] + bytes([v]) + raw[i + 1 :])
        with self.assertRaises(ValueError):
            protocol.Receipt.parse(raw[:-1])

    def test_local_probe_on_current_trial_only_before_map(self):
        raw = bytearray(self.active_map())
        raw[60] = 11
        with self.assertRaises(ValueError):
            protocol.Receipt.parse(raw)
        raw[62:] = bytes(FRAME - 62)
        for cue in (11, 12):
            raw[60] = cue
            self.assertEqual(protocol.Receipt.parse(raw).cue, cue)
        raw[60] = 13
        with self.assertRaises(ValueError):
            protocol.Receipt.parse(raw)

    async def test_verified_return_is_specific_to_image_trial_and_cue(self):
        sent = []
        owner = self

        class Link:
            async def exchange(self, op, data, validate):
                sent.append((op, data))
                return validate(owner.raw(op == protocol.FINISH))

        link = Link()
        receipt = await protocol.identify(link, {"sequence": 3, "kind": 1})
        self.assertNotIn("session", receipt.public())
        self.assertEqual((await protocol.finish(link, receipt)).returning, 1)
        self.assertEqual(
            sent,
            [
                (protocol.IDENTIFY, b""),
                (protocol.FINISH, bytes(range(32)) + struct.pack("<IB", 42, 1)),
            ],
        )
        with self.assertRaisesRegex(ValueError, "Unexpected trial"):
            await protocol.identify(link, {"sha256": "different"})
        with self.assertRaisesRegex(ValueError, "unconfirmed"):
            await protocol.finish(
                link,
                protocol.Receipt.parse(self.raw()[:60] + b"\x02" + self.raw()[61:]),
            )

    async def test_status_can_retry_without_repeating_the_callers_action(self):
        link = AsyncMock()
        receipt = protocol.Receipt.parse(self.raw())
        read = AsyncMock(side_effect=[EOFError("lost observation"), receipt])
        action = AsyncMock(side_effect=EOFError("lost reply"))
        with (
            patch.object(controller, "controller_key"),
            patch.object(controller, "Radio", return_value=link),
            patch.object(controller.Monitor, "open", new=AsyncMock()),
            patch.object(controller, "trial", read),
            patch.object(controller.asyncio, "sleep", new=AsyncMock()),
            patch.object(controller, "sys"),
            self.assertRaisesRegex(EOFError, "lost reply"),
        ):
            async with controller.observe() as (peer, current):
                await action(peer, current)
        self.assertEqual(read.await_count, 2)
        self.assertEqual(link.reconnect.await_count, 2)
        action.assert_awaited_once()
        link.close.assert_awaited_once()


class Media(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.disk = root / "media"
        self.backup = root / "saved"
        self.enterContext(patch.object(volume, "volume_id", return_value="fixture"))
        self.enterContext(patch.object(touch_media, "readback", Path.read_bytes))
        self.enterContext(patch("builtins.print"))
        self.initial = {k: b"paired " + k.encode() for k in volume.PAIR}
        self.initial[slots.UPDATE] = b"a" * slots.FILE_SIZE
        self.initial[touch_media.PRIVATE] = bytes(range(16))
        for name, data in self.initial.items():
            path = self.disk / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        lab = {k: b"study " + k.encode() for k in volume.STUDY}
        volume.switch(self.disk, self.backup, lab)
        self.observer = lab | {volume.TRACE_KEY: b"b" * 16}
        volume.switch(self.disk, self.backup, self.observer, update=True)
        self.kit = self.initial | {
            volume.TRACE_KEY: b"b" * 16,
            volume.BOOT: b"development",
        }
        self.public = {
            k: v
            for k, v in self.kit.items()
            if k not in (touch_media.PRIVATE, volume.TRACE_KEY, slots.UPDATE)
        }

        def prepared(path):
            record = json.loads((path / volume.SEAL).read_text())
            return record, self.kit.copy(), self.public, {"sha256": "entry"}

        self.enterContext(patch.object(medium, "prepared", side_effect=prepared))

    def test_boot_profile_rejects_private_or_unknown_bytes(self):
        for name in (
            volume.TRACE_KEY,
            touch_media.PRIVATE,
            slots.UPDATE,
            "temporary",
            "efi/boot/trace.key",
        ):
            with self.assertRaisesRegex(ValueError, "public files"):
                startup.profile(self.public | {name: b"extra"})

    def test_development_preserves_keys_and_paired_slots(self):
        files, arena, _ = medium.run(self.disk, self.backup, "preview")
        self.assertEqual(files, self.public)
        self.assertEqual(arena, self.initial[slots.UPDATE])
        for wrong in (
            portable.MOUSE,
            portable.NATIVE,
            slots.UPDATE,
            touch_media.PRIVATE,
        ):
            with self.assertRaisesRegex(ValueError, "preserve"):
                volume.switch(
                    self.disk, self.backup, self.kit | {wrong: b"changed"}, update=True
                )
        medium.run(self.disk, self.backup, "install")
        self.assertEqual(controller.installation(self.backup), "entry")
        self.assertEqual(medium.run(self.disk, self.backup, "check")[0], files)
        self.assertEqual(
            {k: p.read_bytes() for k, p in volume.paths(self.disk).items()}, self.kit
        )
        self.assertEqual(
            {
                k: p.read_bytes()
                for k, p in volume.paths(self.backup, private=True).items()
            },
            self.initial,
        )
        self.assertFalse((self.backup / volume.TRACE_KEY).exists())

    def test_restore_only_consumed_mutable_window(self):
        medium.run(self.disk, self.backup, "install")
        original = self.kit[slots.UPDATE]
        active = bytearray(original)
        at = slots.payload(0)
        active[at : at + 16] = b"x" * 16
        self.assertFalse(medium.consumed(original, active))
        active[512:1024] = bytes(512)
        self.assertTrue(medium.consumed(original, active))
        for pos in (0, 511, 512, 1024, at - 1, slots.payload(1), slots.FILE_SIZE - 512):
            active[pos] ^= 1
            self.assertFalse(medium.consumed(original, active))
            active[pos] ^= 1
        p = self.disk / slots.UPDATE
        active[512] = 1
        p.write_bytes(active)
        with self.assertRaises(ValueError):
            medium.run(self.disk, self.backup, "restore")
        active[512] = 0
        p.write_bytes(active)
        seal = self.backup / volume.SEAL
        journal = seal.read_bytes()
        _, readback, _ = medium.run(self.disk, self.backup, "check")
        self.assertEqual(readback, active)
        self.assertEqual(seal.read_bytes(), journal)
        medium.run(self.disk, self.backup, "restore")
        self.assertEqual(
            {k: p.read_bytes() for k, p in volume.paths(self.disk).items()},
            self.initial,
        )
        with self.assertRaises(ValueError):
            controller.installation(self.backup)

    def test_restore_before_first_trial_revokes_installation_record(self):
        medium.run(self.disk, self.backup, "install")
        medium.run(self.disk, self.backup, "restore")
        with self.assertRaises(ValueError):
            controller.installation(self.backup)

    def upgrade(self):
        medium.run(self.disk, self.backup, "install")
        self.enterContext(patch.object(attached, "identify"))
        changes = {name: b"new " + name.encode() for name in attached.CHANGES}
        plan = {
            "volume": "fixture",
            "backup": str(self.backup),
            "previous": volume.summary(self.kit),
            "target": volume.summary(self.kit | changes),
        }
        return plan, changes

    def test_refresh_preserves_consumed_slot_and_is_idempotent(self):
        plan, changes = self.upgrade()
        slot = self.disk / slots.UPDATE
        data = bytearray(slot.read_bytes())
        data[512:1024] = bytes(512)
        data[slots.payload(0)] = 1
        slot.write_bytes(data)
        with patch.object(touch_media, "replace", wraps=touch_media.replace) as copy:
            self.assertEqual(
                attached.apply(self.disk, plan, changes), list(attached.CHANGES)
            )
            self.assertEqual(attached.apply(self.disk, plan, changes), [])
            self.assertEqual(
                [c.args[0] for c in copy.call_args_list],
                [self.disk / n for n in attached.CHANGES],
            )
        self.assertEqual(
            attached.inventory(self.disk)[1], self.kit | changes | {slots.UPDATE: data}
        )
        self.kit.update(changes)
        self.assertEqual(controller.installation(self.backup), "entry")
        medium.run(self.disk, self.backup, "restore")
        self.assertEqual(
            {k: p.read_bytes() for k, p in volume.paths(self.disk).items()},
            self.initial,
        )

    def test_only_resume_exact_refresh_after_interruption(self):
        plan, changes = self.upgrade()
        write = touch_media.replace

        def interrupted(path, data):
            if path.name == "SHA256SUMS":
                raise OSError("removed")
            write(path, data)

        with (
            patch.object(touch_media, "replace", side_effect=interrupted),
            self.assertRaises(OSError),
        ):
            attached.apply(self.disk, plan, changes)
        self.assertEqual((self.disk / volume.BOOT).read_bytes(), self.kit[volume.BOOT])
        (self.backup / volume.NEXT).write_bytes(b'{"pending":')
        with self.assertRaises(ValueError):
            attached.apply(self.disk, plan, changes | {volume.BOOT: b"other"})
        self.assertEqual(
            attached.apply(self.disk, plan, changes), ["SHA256SUMS", volume.BOOT]
        )
        self.assertFalse((self.backup / volume.NEXT).exists())

    def test_refresh_rejects_modified_usb_or_pending_trial(self):
        plan, changes = self.upgrade()
        for name in (
            portable.NATIVE,
            slots.UPDATE,
            volume.TRACE_KEY,
            volume.BOOT,
            portable.MOUSE,
        ):
            path = self.disk / name
            old = path.read_bytes()
            bad = bytearray(old)
            bad[512 if name == slots.UPDATE else 0] ^= 1
            path.write_bytes(bad)
            with self.subTest(name=name), patch.object(touch_media, "replace") as copy:
                with self.assertRaises(ValueError):
                    attached.apply(self.disk, plan, changes)
                copy.assert_not_called()
            path.write_bytes(old)

    def test_refresh_requires_partition_identity_and_volume_id(self):
        plan = {"device": str(self.disk), "volume": "other"}
        with self.assertRaisesRegex(ValueError, "Wrong FAT"):
            attached.identify(self.disk, plan)
        plan["volume"] = "fixture"
        with (
            patch.object(subprocess, "check_output", return_value=str(self.backup)),
            self.assertRaisesRegex(ValueError, "Wrong USB"),
        ):
            attached.identify(self.disk, plan)

    def test_refuse_new_pairing_before_copy(self):
        self.kit[volume.TRACE_KEY] = b"z" * 16
        with self.assertRaisesRegex(ValueError, "pairing changed"):
            medium.run(self.disk, self.backup, "install")
        self.assertEqual(set(volume.paths(self.disk)), volume.ASSISTED)


def read(folder, name):
    return json.loads((folder / (name + ".json")).read_text())


def recorded(folder, name):
    trial = Trial()
    for raw in monitor.recorded(folder / f"{name}.frames"):
        trial.accept(Frame.read(raw))
    return replay(trial, reports=True)


class Evidence(unittest.TestCase):
    def test_same_controls_and_unchanged_input_rule(self):
        for folder in (RESULTS, CALLBACKS, LONG_SESSION):
            with self.subTest(version=folder.name):
                self.check_same_controls(folder)

    def check_same_controls(self, folder):
        cycle = read(folder, "cycle")
        baseline = read(ROOT / "bench/results/input-lab", "rehearsal")["manifest"]
        control = cycle["manifest"]["control"]
        for name in ("learn.c", "layout.c", "trial.h"):
            key = "bench/input_lab/" + name
            self.assertEqual(control["inputs"][key], baseline["inputs"][key])
        for name, count in (("rehearsal", 9), ("handoff", 3), ("portable", 6)):
            doc = read(folder, name)
            manifest = doc["manifest"]
            if name != "portable":
                manifest = manifest["control"]
            self.assertLessEqual(control.keys(), manifest.keys())
            self.assertEqual({k: manifest[k] for k in control}, control)
            self.assertEqual(
                {k: len(v) for k, v in doc["runs"].items()},
                {"kvm": count, "tcg": count},
            )

    def test_four_positions_and_trace_readback(self):
        folder = ROOT / "bench/results/portable-boot/trace-v1"
        before, after, trace = (
            read(folder, name) for name in ("candidate", "readback", "runs")
        )
        refresh.reviewed(before, after["entry"])
        self.assertEqual(after["source"], "readback")
        self.assertEqual(before["runs"], after["runs"])
        self.assertEqual(trace["entry"], after["entry"]["sha256"])
        self.assertNotEqual(trace["entry"], trace["fixture"]["efi"])
        self.assertEqual(
            sha256((folder / "held.png").read_bytes()).hexdigest(), trace["picture"]
        )
        self.assertEqual(
            [(r["source"], r["accelerator"]) for r in trace["runs"]],
            [
                (source, a)
                for source in ("fixture", "usb-tablet")
                for a in ("kvm", "tcg")
            ],
        )
        for r in trace["runs"]:
            self.assertTrue(r["hold_clear_return"])
            self.assertEqual(r["draft"], "t")
            self.assertEqual(r["writes_or_discards"], 0)
            if r["source"] == "fixture":
                self.assertEqual(
                    r["positions"], [[0, 0], [479, 0], [0, 299], [479, 299], [0, 0]]
                )
                self.assertEqual(r["motion"], [-17, 23])
                self.assertEqual(r["zero_release"], [[1345, 1678], [0, 0]])

    def test_development_portable_refresh(self):
        for version in ("v0.13.7", "v0.13.8", portable.VERSION):
            with self.subTest(version=version):
                self.check_refresh(ROOT / "bench/results/portable-boot" / version)

    def check_refresh(self, release):
        folder = release / "development"
        before, after = (read(folder, name) for name in ("candidate", "readback"))
        if release.name != "v0.13.7":
            trace = read(folder, "runs")
            self.assertEqual(trace["entry"], after["entry"]["sha256"])
            self.assertEqual(
                [r["counts_per_mm"] for r in trace["runs"] if r["source"] == "fixture"],
                [[65536, 32768]] * 2,
            )
        refresh.reviewed(before, after["entry"])
        self.assertEqual(after["source"], "readback")
        self.assertEqual(before["runs"], after["runs"])
        with self.assertRaises(ValueError):
            refresh.reviewed(before, {"sha256": "different"})
        before["runs"]["tcg"].pop()
        with self.assertRaises(ValueError):
            refresh.reviewed(before, after["entry"])
        tablet = read(folder, "tablet")
        self.assertEqual(tablet["entry"], after["entry"]["sha256"])
        kit = read(release, "portable")
        self.assertEqual(tablet["version"], kit["version"])
        self.assertEqual(tablet["driver"], kit["drivers"][portable.MOUSE]["sha256"])
        self.assertEqual([r["accelerator"] for r in tablet["runs"]], ["kvm", "tcg"])
        for row in tablet["runs"]:
            self.assertEqual(row["profile"], "usb-tablet")
            self.assertEqual(row["initial"], "USB ABSOLUTE")
            self.assertEqual(row["after"], "INPUT RECEIVED")
            self.assertTrue(row["click"])
            self.assertEqual(row["draft"], "sunrise")
            self.assertEqual(row["disk_writes_or_discards"], 0)

    def test_preview_and_readback_match_the_deployed_entry(self):
        before, after = (read(RESULTS, name) for name in ("preview", "readback"))
        self.assertEqual(before["entry"], after["entry"])
        self.assertEqual(
            after["entry"]["sha256"], read(RESULTS, "physical")["entry_sha256"]
        )
        for record in (before, after):
            self.assertEqual(set(record["runs"]), {"kvm", "tcg"})
            for runs in record["runs"].values():
                self.assertEqual(len(runs), 5)
                self.assertEqual(runs[0]["release"], "v0.13.4")
                self.assertTrue(all(row["unchanged"] for row in runs[:3]))
                self.assertTrue(all(row["disks_unchanged"] for row in runs[3:]))

    @unittest.skipUnless(shutil.which("cc"), "Native replay")
    def test_disposable_guests(self):
        self.check_cycles(RESULTS, "PLUG POLLING")

    @unittest.skipUnless(shutil.which("cc"), "Native replay")
    def test_same_learner_with_plug_callbacks(self):
        folder = CALLBACKS
        self.check_cycles(folder, "PLUG CALLBACK")
        before, after = (read(p, "cycle")["manifest"] for p in (RESULTS, folder))
        for role in ("trial", "host"):
            self.assertEqual(before[role]["inputs"], after[role]["inputs"])
        first, second = (v["control"]["inputs"] for v in (before, after))
        self.assertEqual(set(first), set(second))
        self.assertEqual(
            {k for k in first if first[k] != second[k]}, {"bench/input_lab/source.c"}
        )

    @unittest.skipUnless(shutil.which("cc"), "Native replay")
    def test_long_session_with_and_without_an_interrupted_read(self):
        for test in ("cycle", "reconnect"):
            self.check_cycles(LONG_SESSION, "PLUG CALLBACK", test)
            doc = read(LONG_SESSION, test)
            self.assertEqual(doc["manifest"], read(LONG_SESSION, "cycle")["manifest"])
            for row in doc["runs"]:
                self.assertEqual(row["dropped_read"], test == "reconnect")
                self.assertGreaterEqual(
                    row["observer_connections"], 1 + row["dropped_read"]
                )
                self.assertEqual(row["trial"]["map"]["reports"], 0)
                stats = row["pointer"]["map"]
                self.assertGreaterEqual(stats["reports"], 2)
                self.assertGreaterEqual(stats["frames"], 3)
                self.assertEqual(stats["exit"], "none")

    @unittest.skipUnless(shutil.which("cc"), "Native replay")
    def test_continuous_viewer_through_an_interrupted_map_read(self):
        for name in ("watch", "watch-full"):
            with self.subTest(case=name):
                self.check_watch(name)

    def check_watch(self, name):
        self.check_cycles(LONG_SESSION, "PLUG CALLBACK", name)
        watch_run = read(LONG_SESSION, name)
        self.assertEqual(watch_run["manifest"], read(LONG_SESSION, "cycle")["manifest"])
        for row in watch_run["runs"]:
            self.assertTrue(row["dropped_map_read"])
            self.assertEqual(row["dropped_read"], name == "watch-full")
            self.assertGreaterEqual(
                row["observer_connections"], 2 + row["dropped_read"]
            )
            click = row["pointer"]["map"]
            final = row["pointer"]["after_refresh"]
            self.assertEqual(final["cue"], 10)
            self.assertEqual(final["sha256"], row["trial"]["sha256"])
            self.assertEqual((final["on_map"], final["last_card"]), (0, 2))
            self.assertEqual(click["exit"], "none")
            self.assertEqual(final["map"], click | {"exit": "refresh"})
            self.assertNotIn("session", final)

    def test_map_keeps_screen_when_the_simulated_radio_disappears(self):
        rows = read(LONG_SESSION, "display")
        trials = {
            read(p, "cycle")["manifest"]["version"]: p
            for p in (CALLBACKS, LONG_SESSION)
        }
        self.assertCountEqual(
            [(r["version"], r["accelerator"]) for r in rows],
            [(v, a) for v in trials for a in ("kvm", "tcg")],
        )
        for row in rows:
            origin = trials[row["version"]]
            current = origin == LONG_SESSION
            self.assertEqual(
                row["sha256"], read(origin, "cycle")["manifest"]["trial"]["sha256"]
            )
            self.assertEqual(row["size"], [1920, 1080])
            self.assertEqual(row["usb_devices"], [3, 2])
            self.assertEqual(
                row["changed_rows"], [] if current else list(range(57, 78))
            )
            self.assertEqual(row["map_after_removal"], current)
            self.assertEqual(row["map_after_click"], current)
            self.assertTrue(
                row["second_click"]
                and row["trial_consumed"]
                and row["internal_identical"]
            )
            self.assertEqual(row["after_refresh"], "input menu")
            accel = LONG_SESSION / row["accelerator"]
            suffix = 14 if current else 13
            before, removed, clicked = (
                (accel / f"radio-{stage}-{suffix}.png").read_bytes()
                for stage in ("before", "removed", "second")
            )
            self.assertEqual(before == removed, current)
            self.assertNotEqual(removed, clicked)

    def test_unattended_boot_and_two_clicks(self):
        for control, folder in [(True, CALLBACKS), (False, LONG_SESSION)]:
            manifest = read(folder, "cycle")["manifest"]
            for name in ("dwell", "motion"):
                result = read(LONG_SESSION, name + ("-control" if control else ""))
                self.assertEqual(result["version"], manifest["version"])
                seconds = result["requested_seconds"]
                self.assertEqual(seconds, 315 if name == "dwell" else 2)
                self.assertCountEqual(
                    [r["accelerator"] for r in result["runs"]], ["kvm", "tcg"]
                )
                for row in result["runs"]:
                    self.assertEqual(
                        row["trial"]["sha256"], manifest["trial"]["sha256"]
                    )
                    self.assertEqual(
                        (row["returned_slot"], row["returned_sequence"]), (1, 2)
                    )
                    self.assertTrue(row["internal_identical"])
                    self.assertEqual(row["internal_write_or_discard_attempts"], 0)
                    if name == "motion":
                        self.assertEqual(row["motion"]["first_card"], "PROCESSOR")
                        self.assertEqual(row["motion"]["motion_steps"], 512)
                        self.assertEqual(
                            row["trial"]["last_card"],
                            1 if row["motion"]["second_click"] else 2,
                        )
                    if not control:
                        dwell.verify(row, seconds)
                    elif name == "dwell":
                        self.assertEqual(row["resets_while_idle"], ["guest-reset"])
                        self.assertFalse(row["finish_acknowledged"])
                        self.assertLess(row["idle_seconds"], seconds)
                        with self.assertRaises(ValueError):
                            dwell.verify(row, seconds)

    def check_cycles(self, folder, operation, test="cycle"):
        cycles = read(folder, test)
        payload = cycles["manifest"]["trial"]
        self.assertCountEqual(
            [r["accelerator"] for r in cycles["runs"]], ["kvm", "tcg"]
        )
        for row in cycles["runs"]:
            accel = row["accelerator"]
            self.assertEqual(row["firmware_next"], [None, row["usb_option"], None])
            self.assertEqual(row["resets"], ["guest-reset"])
            self.assertEqual(row["trial"]["sha256"], payload["sha256"])
            self.assertEqual(row["trial"]["length"], payload["bytes"])
            self.assertEqual(row["confirmed"]["slot"], 1)
            self.assertEqual(row["confirmed"]["version"], "v0.13.4")
            self.assertTrue(row["boot_order_unchanged"] and row["trial_consumed"])
            self.assertTrue(row["returned_without_reset"] and row["internal_identical"])
            self.assertEqual(row["internal_write_or_discard_attempts"], 0)
            if test in ("reconnect", "watch-full"):
                self.assertEqual(row["route"]["exact"], 1)
            else:
                self.assertEqual(row["route"]["short_match"], 1)
                self.assertEqual(row["route"]["extra_bytes"], 6)
            data = recorded(folder / accel, "plug" if test == "cycle" else test)
            self.assertEqual(data["reply"]["operation"], operation)
            self.assertEqual(data["reply"], row["pointer"]["access"])
            self.assertEqual(data["selected_by"], "Bluetooth")
            self.assertEqual(data["timing"], row["pointer"]["timing"])
            self.assertEqual((data["samples"], data["verdict"]), (30, "passed"))
            self.assertEqual(row["pointer"]["map_card"], 2)
            self.assertFalse(row["pointer"]["keyboard_counted"])
            self.assertEqual(
                run.same_learning(data),
                run.same_learning(recorded(RESULTS / accel, "control")),
            )

    def check_physical(self, folder):
        data = read(folder, "physical")
        cycle = read(folder, "cycle")
        self.assertEqual(data["version"], cycle["manifest"]["version"])
        self.assertEqual(data["trial"]["sha256"], cycle["manifest"]["trial"]["sha256"])
        self.assertEqual(data["trial"]["length"], cycle["manifest"]["trial"]["bytes"])
        self.assertEqual(
            data["publication"]["candidate_sha256"], data["trial"]["sha256"]
        )
        self.assertEqual(data["publication"]["done"], data["trial"]["length"])
        # The first trial also clears and flushes the old A record.
        retire = int(bool(data["before"]["kind_a"]))
        self.assertEqual(data["publication"]["syncs"], 3 + retire)
        self.assertEqual(
            data["publication"]["writes"],
            (data["trial"]["length"] + 4095) // 4096 + 1 + retire,
        )
        last = "finish" if folder == RESULTS else "after_refresh"
        for phase in ("observed", last):
            self.assertLessEqual(data["trial"].items(), data[phase].items())
        self.assertTrue(data["restart_acknowledged"])
        self.assertEqual(data["selection"]["selected"], 1)
        after = data["returned"]["boot"]
        self.assertEqual(after["sha256"], data["before"]["sha256"])
        self.assertEqual(
            (after["slot"], after["sequence"], after["kind"]), (1, 2, slots.KEEP)
        )
        for field in ("fault", "kind_a", "seq_a", "selected", "reboot_blocked"):
            self.assertEqual(after[field], 0)
        return data

    def test_predator_first_read_failed_after_binding(self):
        data = self.check_physical(RESULTS)
        self.assertTrue(data["return_acknowledged"])
        self.assertEqual(data["previous_reboot_blocked"], 4)
        self.assertEqual(data["route"]["short_match"], 1)
        self.assertEqual(data["route"]["option_port"], 0)
        before, plug, after = data["attempts"]
        self.assertEqual(before, after)
        self.assertEqual(before["reply"]["operation"], "CHILD CONTROLLER")
        self.assertEqual(before["reply"]["detail"], 0x31878C87)
        self.assertEqual(plug["reply"]["operation"], "PLUG POLLING")
        self.assertEqual(plug["samples"], 0)
        self.assertEqual(plug["verdict"], "stopped")
        (rest,) = plug["cues"]
        self.assertEqual(rest["reply"]["operation"], "USB READ")
        self.assertEqual(rest["reply"]["efi"], "8000000000000002")

    def test_predator_after_long_idle(self):
        data = self.check_physical(LONG_SESSION)
        previous = read(CALLBACKS, "physical")
        self.assertEqual(data["before"], previous["returned"]["boot"])
        self.assertGreaterEqual(data["unattended_seconds_before_status"], 315)
        self.assertEqual(data["observed"], data["after_wait"])
        self.assertEqual(data["observed"]["map"]["reports"], 0)
        (trial,) = data["attempts"]
        self.assertEqual(trial["reply"]["operation"], "PLUG CALLBACK")
        self.assertEqual(trial["fields"], previous["attempts"][0]["fields"])
        self.assertEqual(trial["samples"], 572)
        self.assertEqual((trial["verdict"], trial["replay"]), ("passed", "matched"))
        self.assertEqual(
            [c["total"] for c in trial["cues"]], [0, 144, 259, 263, 386, 513, 572]
        )
        self.assertEqual(
            [c["cause"] for c in trial["cues"]], ["keyboard"] * 6 + ["report"]
        )
        self.assertNotIn("reports", trial)
        self.assertEqual(data["operator_confirmed_cards"], [2, 1])
        self.assertTrue(
            data["operator_reported_intact_header"]
            and data["operator_reported_refresh_worked"]
        )
        self.assertEqual(data["interrupted_status_calls"], 2)
        final = data["after_refresh"]
        self.assertEqual((final["on_map"], final["last_card"]), (0, 1))
        self.assertEqual(
            final["map"],
            {"reports": 230, "frames": 231, "max_batch": 1, "exit": "refresh"},
        )
        self.assertEqual(final, data["finish"])
        self.assertTrue(data["return_acknowledged"])
        self.assertEqual(data["returned"]["version"], "v0.13.4")

    def test_predator_callback_and_mouse_only_card(self):
        data = self.check_physical(CALLBACKS)
        self.assertEqual(data["before"], read(RESULTS, "physical")["returned"]["boot"])
        (trial,) = data["attempts"]
        self.assertEqual(trial["reply"]["operation"], "PLUG CALLBACK")
        self.assertEqual(trial["reply"]["efi"], "0000000000000000")
        self.assertEqual(trial["selected_by"], "Bluetooth")
        self.assertEqual(trial["samples"], 919)
        self.assertEqual(trial["fields"], [[8, 8, 1], [16, 8, 1], [0, 1, 1]])
        self.assertEqual((trial["verdict"], trial["replay"]), ("passed", "matched"))
        self.assertEqual(
            [c["total"] for c in trial["cues"]], [0, 216, 472, 476, 665, 846, 919]
        )
        self.assertEqual(
            [c["cause"] for c in trial["cues"]], ["keyboard"] * 6 + ["report"]
        )
        self.assertEqual(
            [c["next"] for c in trial["cues"]],
            ["right", "down", "click", "left", "up", "target", "passed"],
        )
        self.assertEqual(
            data["after_refresh"]["last_card"], data["operator_confirmed_card"]
        )
        self.assertEqual(data["operator_confirmed_card"], 2)
        self.assertFalse(data["after_refresh"]["on_map"])
        self.assertTrue(data["operator_reported_partial_freeze"])
        self.assertTrue(data["operator_reported_refresh_worked"])
        self.assertFalse(data["finish_requested"])
        self.assertEqual(data["return_cause"], "unobserved")
        self.assertNotIn("return_acknowledged", data)
        self.assertNotIn("reports", trial)
        time = trial["timing"]
        self.assertEqual(
            time["mean_feed_us"],
            round(
                1000 * time["feed_ticks"] / (trial["samples"] * time["ticks_per_ms"]), 3
            ),
        )
