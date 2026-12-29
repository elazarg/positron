"""Fast checks for the VM-only portable workspace. No VM or machine device required."""

import json
import shutil
import socket
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from bench.operator.note_folder import ObservedFolder
from bench.portable_boot.guest import WRITES
from bench.portable_keep import build, preview
from bench.portable_keep.__main__ import Store
from bench.portable_keep.service import HEADER, HELLO, UNAVAILABLE, Frame, Service
from tests.git_history import require_revision
from tools import build_x86, kloc, portable

ROOT = build_x86.ROOT
RESULTS = ROOT / "bench/results/workspace/portable-keep-v2"
FIRST = "b85204d787bea016c3a852c6881ba3bebcf3e82d"


class Local(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_confirm_edit_replace_and_read_back(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "test"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O1",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    portable.CORE,
                    ROOT / "tests/native/portable_keep.c",
                    portable.CORE / "keep.c",
                    portable.CORE / "desktop.c",
                    "-o",
                    exe,
                ],
                check=True,
            )
            subprocess.run([exe], check=True, timeout=10)

    def test_fragmented_wrong_or_truncated_request(self):
        expected = Frame(b"W", 47, data=b"sun")
        raw = expected.encode()
        stream = Mock()
        stream.recv.side_effect = [raw[:3], raw[3:8], raw[8:15], raw[15:16], raw[16:]]
        self.assertEqual(Frame.receive(stream), expected)
        for parts in ([raw[:15], raw[15:-1], b""], [raw[:5], b""]):
            stream.recv.side_effect = parts
            with self.assertRaises(EOFError):
                Frame.receive(stream)
        stream.recv.side_effect = [HEADER.pack(b"W", 1, 1, 4097, 0, 47)]
        with self.assertRaisesRegex(ValueError, "Oversized"):
            Frame.receive(stream)
        mock = Mock(port=stream)
        mock.service.binding = 47
        stream.recv.side_effect = [raw[:15], b"sin"]
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            Store.expect(mock, b"W", b"sun")

    def test_folder_requires_current_selection_and_one_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = ObservedFolder(Path(tmp) / "selected")
            self.addCleanup(folder.close)
            service = Service(folder)
            key = service.binding
            self.assertEqual(service.reply(HELLO), Frame(b"O", key, 0))
            data = b"a" * 4096
            write = Frame(b"W", key, data=data)
            self.assertEqual(service.reply(write).op, b"X")
            self.assertEqual(service.reply(Frame(b"Q", key)).op, b"O")
            for wrong in (
                Frame(b"W", 0, data=data),
                Frame(b"W", key, 2, data=data),
                Frame(b"W", key, data=data, slot=2),
            ):
                self.assertEqual(service.reply(wrong).op, b"X")
            with self.assertRaisesRegex(ValueError, "Oversized"):
                service.reply(Frame(b"W", key, data=data + b"."))
            self.assertFalse(folder.puts)
            self.assertEqual(service.reply(write).op, b"A")
            self.assertEqual(service.reply(write).op, b"X")
            self.assertEqual(folder.puts, [1])
            self.assertEqual(
                service.reply(Frame(b"R", key, number=9)),
                Frame(b"D", key, number=9, data=data),
            )
            self.assertEqual(Service(folder).reply(write).op, b"X")

    def test_failed_sync_permits_only_a_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = ObservedFolder(Path(tmp))
            self.addCleanup(folder.close)
            service = Service(folder)
            key = service.binding
            service.reply(Frame(b"Q", key))
            folder._sync_directory = Mock(side_effect=OSError("sync interrupted"))
            request = Frame(b"W", key, data=b"blue")
            self.assertEqual(service.reply(request), Frame(b"O", 0, 0, slot=0))
            self.assertEqual(service.reply(request).op, b"X")
            self.assertEqual(service.reply(Frame(b"R", key, number=1)).data, b"blue")
            self.assertEqual(folder.puts, [1])

    def test_directory_errors_leave_the_preview_socket_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = ObservedFolder(Path(tmp))
            self.addCleanup(folder.close)
            service = Service(folder)
            host, guest = socket.socketpair()
            self.addCleanup(host.close)
            self.addCleanup(guest.close)
            guest.settimeout(2)
            host.settimeout(2)

            def exchange(request):
                guest.sendall(request.encode())
                service.exchange(host)
                return Frame.receive(guest)

            key = service.binding
            query = Frame(b"Q", key)
            write = Frame(b"W", key, data=b"sun")
            for request in (HELLO, query, write):
                with patch(
                    "bench.portable_keep.service.os.listdir",
                    side_effect=OSError("I/O error"),
                ):
                    self.assertEqual(exchange(request), UNAVAILABLE)
                self.assertFalse(service.queried or service.attempted or folder.puts)
                self.assertEqual(exchange(query), Frame(b"O", key, 0))
            self.assertEqual(
                exchange(Frame(b"R", key, number=1)), Frame(b"N", key, number=1)
            )
            self.assertFalse(folder.puts or folder.reads)

    def test_replacement_between_offer_and_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selected"
            folder = ObservedFolder(path)
            self.addCleanup(folder.close)
            service = Service(folder)
            service.reply(Frame(b"Q", service.binding))
            path.rename(Path(tmp) / "old")
            path.mkdir()
            self.assertEqual(
                service.reply(Frame(b"W", service.binding, data=b"red")).op, b"X"
            )
            self.assertFalse(folder.puts)
            self.assertFalse(list(path.iterdir()))
            self.assertFalse(list((Path(tmp) / "old").iterdir()))

    def test_preview_refuses_missing_or_occupied_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "folder"
            with self.assertRaisesRegex(ValueError, "existing empty"):
                preview.run(Path(tmp), "tcg", False, path)
            path.mkdir()
            (path / "other").write_bytes(b"keep")
            with self.assertRaisesRegex(ValueError, "empty folder"):
                preview.run(Path(tmp), "tcg", False, path)
            self.assertEqual((path / "other").read_bytes(), b"keep")


class Evidence(unittest.TestCase):
    directory = RESULTS
    version = build.VERSION

    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((cls.directory / "trial.json").read_text())

    def snapshot(self):
        # The experiment predated the portable HID changes. Keep checking
        # the live keep adapter and recover the shared UI from that build.
        revision = "884e3fb3edaaac4576c0b84941afa2c14f3d7602"
        require_revision(self, revision)
        files = build.sources()
        for name in ("main.c", "graphics.c", "driver.h"):
            path = "gate/x86/portable/" + name
            files[path] = subprocess.check_output(
                ["git", "show", revision + ":" + path], cwd=ROOT
            )
        return files

    def test_exact_guest_sources_budget_and_unchanged_standalone_kit(self):
        files = self.snapshot()
        info = self.record["build"]
        self.assertFalse(self.record["smoke"])
        self.assertEqual(info["version"], self.version)
        self.assertEqual(
            info["inputs"], {k: sha256(v).hexdigest() for k, v in files.items()}
        )
        self.assertEqual(sum(kloc.native_lines(files.items()).values()), info["lines"])
        self.assertLessEqual(info["lines"], kloc.BUDGETS["stage1"])
        self.assertFalse(any("/touch/" in k or "/ble/" in k for k in files))
        baseline = json.loads(
            (
                ROOT / "bench/results/portable-boot" / "v0.13.6" / "clang21.json"
            ).read_text()
        )
        for field, value in self.record["portable"].items():
            self.assertEqual(value, baseline[field])
        self.assertNotEqual(info["efi_sha256"], baseline["efi_sha256"])
        self.assertFalse(set(build.EXTRA) & set(portable.inputs()))

    def test_screen_files(self):
        names = {
            "compact.png",
            "waiting.png",
            "verified.png",
            "unknown.png",
            "conflict.png",
        }
        if self.directory == RESULTS:
            names.update({"changed.png", "restored.png"})
        self.assertEqual(
            self.record["screens"],
            {
                name: sha256((self.directory / name).read_bytes()).hexdigest()
                for name in names
            },
        )

    def test_recovery_and_controls_on_both_accelerators(self):
        rows = self.record["runs"]
        self.assertCountEqual(
            [(r["accelerator"], r["case"]) for r in rows],
            [
                (accel, case)
                for accel in ("kvm", "tcg")
                for case in ("graphics", "text", "conflict", "ack")
            ],
        )
        for r in rows:
            with self.subTest(case=r["case"], accelerator=r["accelerator"]):
                main = r["case"] in {"graphics", "text"}
                retry = r["case"] in {"text", "ack"}
                conflict = r["case"] == "conflict"
                self.assertEqual(
                    r["board"], "i440fx-uhci" if r["case"] == "ack" else "q35"
                )
                self.assertEqual(r["keyboard"], "usb" if retry else "i8042")
                self.assertEqual(
                    r["edits_with_socket_closed"],
                    ["sunrises", "sunrise"] if r["case"] == "ack" else [],
                )
                if main:
                    self.assertGreaterEqual(r["offline_ms"], 60000)
                self.assertEqual(r["worker_replacements"], 2 if main else 1)
                self.assertIs(r["obsolete_refused"], main)
                self.assertIs(r["write_reply"], r["case"] == "ack")
                self.assertEqual((r["writes"], r["reads"]), (1, 2 if retry else 1))
                wanted = [("Q", 0, 0), ("W", 3, 0), ("R", 0, 1)]
                if retry:
                    wanted.append(("R", 0, 2))
                self.assertEqual(
                    r["requests"],
                    [
                        {
                            "op": op,
                            "store": 1,
                            "revision": 1,
                            "bytes": size,
                            "read": seq,
                        }
                        for op, size, seq in wanted
                    ],
                )
                digest = sha256(b"sun").hexdigest()
                name = "positron-00000001.txt"
                folder = [["put", 1, digest]]
                if r["case"] == "graphics":
                    folder.append(["linked", name])
                self.assertEqual(
                    r["folder"],
                    [*folder, ["directory synced", name], ["read", 1, digest]],
                )
                self.assertEqual((r["draft"], r["reopened"]), ("sunrise", "sun"))
                self.assertEqual(r["returned"], "sin" if conflict else "sun")
                progress = r["observed"]
                self.assertEqual(progress[0], "RAM only")
                self.assertIn("Waiting for VM store    /    Edits in RAM", progress)
                self.assertEqual(
                    "Readback unavailable    /    Result unknown" in progress, retry
                )
                result = (
                    "Conflict    /    Draft in RAM"
                    if conflict
                    else "Earlier revision verified  /  Current edits in RAM"
                )
                self.assertEqual(progress[-2:], [result, result])
                self.assertFalse(
                    any("revision verified" in state for state in progress[:-2])
                )
                self.assertEqual(
                    r["disk_counters"],
                    {name: dict.fromkeys(WRITES, 0) for name in ("stick", "internal")},
                )


class FirstTrial(Evidence):
    directory = RESULTS.with_name("portable-keep-v1")
    version = "v0.13.15-vm"

    def snapshot(self):
        require_revision(self, FIRST)
        return {
            name: portable._pins(b"", b"")
            if name == "pins.c"
            else subprocess.check_output(["git", "show", FIRST + ":" + name], cwd=ROOT)
            for name in self.record["build"]["inputs"]
        }


class Attachments(unittest.TestCase):
    def test_same_path_number_and_bytes_still_require_the_selected_folder(self):
        rows = json.loads((RESULTS / "trial.json").read_text())["attachments"]
        self.assertEqual([r["accelerator"] for r in rows], ["kvm", "tcg"])
        for r, word in zip(rows, ("cedar", "willow"), strict=True):
            self.assertEqual(r["reconnections"], 3)
            self.assertEqual(r["confirmed"], word)
            self.assertEqual(r["draft"], word + "tree")
            self.assertEqual(r["replacement"], [])
            digest = sha256(word.encode()).hexdigest()
            self.assertEqual(
                r["folder"],
                [
                    ["put", 1, digest],
                    ["directory synced", "positron-00000001.txt"],
                    ["read", 1, digest],
                ],
            )
            self.assertEqual(
                r["exchange"],
                [list(v) for v in ("HO", "QX", "QX", "QO", "WA", "RX", "QO", "RD")],
            )
            self.assertEqual(
                r["observed"],
                ["Folder changed    /    Draft in RAM"] * 3
                + ["Checking VM store    /    Edits in RAM"] * 2
                + [
                    "Folder changed    /    Result unknown",
                    "Earlier revision verified  /  Current edits in RAM",
                ],
            )
