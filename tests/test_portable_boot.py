"""Portable workspace, simulated firmware, packaging and recorded observations."""

import json
import platform
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from bench.boot_cycle import operator
from bench.portable_boot import firmware
from bench.portable_boot import kit as copied
from bench.portable_boot.__main__ import PROFILES
from bench.portable_boot.guest import BOARDS, WRITES
from bench.portable_boot.observe import Screen
from harness.worlds import portable as preview
from tools import build_x86, kloc, portable, usb_programs, x86_media
from tools.boot_cycle import build, release

ROOT = build_x86.ROOT
RESULTS = ROOT / "bench/results/portable-boot"
X64 = platform.machine().lower() in ("x86_64", "amd64")


@unittest.skipUnless(shutil.which("cc"), "C compiler")
class Native(unittest.TestCase):
    def exercise(self, name, *, firmware=False):
        options = [
            "cc",
            "-std=c11",
            "-O1",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            portable.CORE,
            ROOT / "tests/native" / f"{name}.c",
            portable.CORE / "desktop.c",
        ]
        if firmware:
            options += [
                "-I",
                portable.ADAPTER,
                "-I",
                build_x86.SOURCE / "touch/boot",
                f'-DPORTABLE_VERSION="{portable.VERSION.upper()}"',
                *(
                    portable.ADAPTER / (unit + ".c")
                    for unit in ("discover", "graphics", "text", "mouse")
                ),
            ]
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "test"
            subprocess.run([*options, "-o", binary], check=True)
            subprocess.run([binary], check=True, timeout=15)

    def test_workspace_without_efi_or_hardware(self):
        self.exercise("portable")

    @unittest.skipUnless(X64, "x86-64 CPUID")
    def test_discovery_input_routing_and_display_backends(self):
        self.exercise("portable_efi", firmware=True)

    @unittest.skipUnless(X64, "x86-64 CPUID")
    def test_optional_mouse_and_laptop_profile_decisions(self):
        self.exercise("portable_usb", firmware=True)


class Kit(unittest.TestCase):
    def test_preview_exports_no_host_disk_network_or_control_socket(self):
        for console in (False, True):
            command = preview.command("tcg", console)
            self.assertNotIn("-qmp", command)
            self.assertEqual(command[command.index("-nic") + 1], "none")
            self.assertEqual(command[command.index("-monitor") + 1], "none")
            self.assertEqual(
                [s.split("file=")[-1] for s in command if "file=" in s],
                ["code.fd", "vars.fd", "usb.img"],
            )
            self.assertIn(
                "if=none,id=stick,format=raw,readonly=on,file=usb.img", command
            )
            self.assertEqual("stdio" in command, console)

    def test_kit_contains_only_application_and_guide(self):
        app = b"A synthetic program for the archive test"
        kit = portable.archive(app)
        self.assertEqual(kit, portable.archive(app))
        with zipfile.ZipFile(BytesIO(kit)) as data:
            self.assertEqual(
                data.namelist(), ["EFI/BOOT/BOOTX64.EFI", "START-HERE.txt"]
            )
            self.assertEqual(data.read(x86_media.PATH), app)
            self.assertIn(b"RAM", data.read("START-HERE.txt"))

    def test_copy_requires_current_intact_archive(self):
        app = b"Example"
        kit = portable.archive(app)
        self.assertEqual(copied.contents(kit, app)[x86_media.PATH], app)
        for other in (kit[:-1], kit + b"extra", portable.archive(b"Older")):
            with self.subTest(size=len(other)), self.assertRaises(ValueError):
                copied.contents(other, app)

    def test_screen_rejects_incomplete_frames_and_unknown_glyphs(self):
        with self.assertRaises(ValueError):
            Screen(b"P6\n640 400\n255\nabcd")
        s = Screen(b"P6\n640 360\n255\n" + bytes(640 * 360 * 3))
        self.assertFalse(s.home())
        for text in ("", "?", "\u2603", "\n"):
            self.assertFalse(s.says(0, 0, text))
        self.assertFalse(s.says(-1, 0, " "))
        self.assertFalse(s.says(639, 0, " "))

    def test_portable_and_optional_inputs(self):
        plain = json.loads((RESULTS / "portable.json").read_text())
        managed = json.loads(usb_programs.CATALOGS[release.PORTABLE].read_text())
        extra = managed["portable"]
        self.assertEqual(
            set(extra["inputs"]) - set(plain["inputs"]),
            {"gate/x86/touch/boot/profiles.c"},
        )
        for mode, record in ((False, plain), (True, extra)):
            self.assertEqual(record["laptop_handoff"], mode)
            self.assertEqual(record["version"], portable.VERSION)
            self.assertEqual(
                record["inputs"],
                {
                    path: sha256(data).hexdigest()
                    for path, data in portable.inputs(laptops=mode).items()
                },
            )
            self.assertEqual(record["lines"], portable.line_count(laptops=mode))
            self.assertLessEqual(record["lines"], kloc.BUDGETS["stage1"])
        self.assertFalse(
            any("/touch/" in name or "/ble/" in name for name in plain["inputs"])
        )
        self.assertEqual(plain["kit"]["name"], portable.ARCHIVE)
        self.assertEqual(plain["media"]["path"], x86_media.PATH)
        for name in ("efi_sha256", "efi_bytes"):
            self.assertEqual(plain[name], plain["media"][name])
        self.assertNotEqual(plain["efi_sha256"], extra["efi_sha256"])
        self.assertEqual(extra["efi_sha256"], managed["inputs"]["portable"])
        with self.assertRaises(ValueError):
            build.footprint(managed | {"portable": plain})


class Storage(unittest.TestCase):
    def test_control_disk_has_an_esp_but_no_boot_file(self):
        disk = firmware.empty_esp("internal")
        x86_media._read_gpt(disk)
        self.assertIn(b"FAT32   ", disk)
        self.assertNotIn(b"BOOTX64 EFI", disk)
        self.assertEqual(firmware.variable_size(disk), 0)
        with self.assertRaises(ValueError):
            x86_media.verify(disk)

    def test_no_storage_change_after_first_screen(self):
        stats = dict.fromkeys(WRITES, 0)
        before = {"stick": stats}
        originals = {"stick": b"original"}
        with tempfile.TemporaryDirectory() as tmp:
            fake = SimpleNamespace(work=Path(tmp))
            disk = fake.work / "stick.img"
            disk.write_bytes(originals["stick"])
            fake.drive_stats = lambda: before
            self.assertEqual(firmware.writes(fake, before, originals, None), {})
            with self.assertRaisesRegex(ValueError, "No evidence"):
                firmware.writes(fake, before, originals, "stick")
            disk.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Unexpected disk"):
                firmware.writes(fake, before, originals, None)
            for key in WRITES:
                fake.drive_stats = lambda field=key: {"stick": stats | {field: 1}}
                with (
                    self.subTest(key=key),
                    self.assertRaisesRegex(ValueError, "counters"),
                ):
                    firmware.writes(fake, before, originals, "stick")


class Recorded(unittest.TestCase):
    def test_firmware_activity_and_empty_disk_controls(self):
        data = json.loads((RESULTS / "firmware.json").read_text())
        original = json.loads((RESULTS / "portable.json").read_text())
        for name in ("kit", "version", "efi_sha256"):
            self.assertEqual(data[name], original[name])
        self.assertEqual(data["gpt_sha256"], original["media"]["image_sha256"])
        self.assertEqual(data["uboot_sha256"], firmware.UBOOT)
        for name in ("internal", "usb"):
            self.assertEqual(
                data["empty_efi_sha256"][name],
                sha256(firmware.empty_esp(name)).hexdigest(),
            )
        self.assertEqual(
            [(r["firmware"], r["accelerator"]) for r in data["runs"]],
            [(f, a) for f in ("OVMF", "U-Boot") for a in ("kvm", "tcg")],
        )
        apps = [(d, esp) for d in ("whole", "mbr", "gpt") for esp in (False, True)]
        for run in data["runs"]:
            uboot = run["firmware"] == "U-Boot"
            rows = run["cases"]
            self.assertEqual(len(rows), 9 if uboot else 6)
            self.assertEqual([(c["usb"], c["nvme_esp"]) for c in rows[:6]], apps)
            for c in rows[:6]:
                self.assertEqual(c["map"], [1280, 1024])
                self.assertEqual(c["list"], "no records" if uboot else "PCI")
                self.assertIs(c["edit_and_selection_retained"], True)
                self.assertEqual(c["writes_or_discards_after_map"], 0)
            for c in rows:
                system_partition = c["nvme_esp"] or c["usb"] in ("gpt", "empty")
                video_failed = c.get("firmware_stop") == "Failed to set up video"
                if not uboot or not system_partition or video_failed:
                    self.assertEqual(c["unchanged"], ["stick", "internal"])
                    self.assertNotIn("ubootefi.var", c)
                else:
                    internal = c["nvme_esp"]
                    self.assertEqual(
                        c["unchanged"], ["stick" if internal else "internal"]
                    )
                    self.assertEqual(
                        c["ubootefi.var"],
                        {
                            "drive": "internal" if internal else "stick",
                            "file_bytes": 528,
                            "written_bytes": 17408 if internal else 9216,
                            "writes": 14 if internal else 8,
                        },
                    )
            if uboot:
                for i in (6, 7):
                    self.assertEqual(rows[i]["usb"], "empty")
                    self.assertEqual(rows[i]["firmware_stop"], "(0 bootflows, 0 valid)")
                    self.assertEqual(
                        rows[i]["ubootefi.var"], rows[i - 2]["ubootefi.var"]
                    )
                self.assertEqual(rows[8]["firmware_stop"], "Failed to set up video")

    def test_fat32_copies_booted_the_recorded_kit(self):
        copy = json.loads((RESULTS / "kit.json").read_text())
        original = json.loads((RESULTS / "portable.json").read_text())
        for field in ("version", "kit", "efi_sha256"):
            self.assertEqual(copy[field], original[field])
        self.assertEqual(copy["files"], ["EFI/BOOT/BOOTX64.EFI", "START-HERE.txt"])
        self.assertEqual(
            [
                (r["layout"], r["fat32_first_sector"], r["accelerator"])
                for r in copy["runs"]
            ],
            [
                (layout, sector, accel)
                for layout, sector in (("whole", 0), ("mbr", 2048))
                for accel in ("kvm", "tcg")
            ],
        )
        for row in copy["runs"]:
            self.assertEqual(row["keyboard"], "usb")
            self.assertEqual(row["write_or_discard_attempts"], 0)
            for key in (
                "offline_map",
                "list",
                "edit_retained",
                "selection_retained",
                "usb_unchanged",
                "nvme_unchanged",
            ):
                self.assertIs(row[key], True, key)

    def runs(self, name):
        data = json.loads((RESULTS / f"{name}.json").read_text())
        self.assertEqual(data["version"], portable.VERSION)
        self.assertEqual([r["accelerator"] for r in data["runs"]], ["kvm", "tcg"])
        for run in data["runs"]:
            for row in run["boots"]:
                self.assertIs(row["usb_unchanged"], True)
                self.assertIs(row["nvme_unchanged"], True)
            yield run

    def test_local_on_every_guest(self):
        for run in self.runs("portable"):
            self.assertEqual([b["profile"] for b in run["boots"]], [*PROFILES, "text"])
            for row in run["boots"]:
                self.assertEqual(row["write_or_discard_attempts"], 0)
                if row["profile"] == "text":
                    self.assertFalse(row["vga"])
                    self.assertTrue(row["edit_retained"])
                    continue
                self.assertEqual(
                    tuple(row[k] for k in ("chipset", "usb_controller", "graphics")),
                    BOARDS.get(row["profile"], BOARDS["q35"]),
                )
                self.assertEqual(
                    tuple(
                        row[k]
                        for k in ("width", "height", "keyboard", "usb_click", "rdrand")
                    ),
                    PROFILES[row["profile"]],
                )
                self.assertTrue(
                    row["offline_map"] and row["selection_retained"] and row["list"]
                )
                if row["keyboard"]:
                    self.assertTrue(row["edit_retained"])
                else:
                    self.assertTrue(row["usb_click"] and row["paged"])

    def test_mouse_replacement_requires_fresh_input(self):
        for run in self.runs("portable"):
            rows = run["replacement"]
            self.assertEqual(
                [r["usb_controller"] for r in rows], [b[1] for b in BOARDS.values()]
            )
            for row in rows:
                self.assertEqual(
                    row["ports"],
                    [2, 2 if row["usb_controller"] == "piix3-usb-uhci" else 3],
                )
                self.assertEqual(row["clicks"], 2)
                self.assertFalse(row["manual_refresh"])
                self.assertTrue(row["selection_retained"] and row["edit_retained"])
                self.assertTrue(row["nvme_unchanged"] and row["usb_unchanged"])
                self.assertEqual(row["write_or_discard_attempts"], 0)

    def test_compatible_laptops_are_optional(self):
        for run in self.runs("managed"):
            self.assertEqual(
                [b["case"] for b in run["boots"]],
                [
                    "ordinary",
                    "Predator",
                    "ThinkPad",
                    "wrong-port",
                    "wrong-display",
                    "space",
                    "missing-firmware",
                ],
            )
            for row in run["boots"]:
                if row["case"] in ("Predator", "ThinkPad"):
                    self.assertEqual(row["workspace"], "dashboard")
                    self.assertEqual(row["version_in_pixels"], portable.VERSION)
                    self.assertEqual(row["receiver"], release.PORTABLE)
                    self.assertEqual(row["generation"], 13)
                    self.assertEqual(row["retries"], 0)
                else:
                    self.assertTrue(row["typed"])
                    if row["case"] == "missing-firmware":
                        self.assertEqual(row["workspace"], "recovery pad")
                        self.assertGreater(row["radio_commands"], 0)
                    else:
                        self.assertEqual(row["workspace"], "portable")
                        if row["case"] != "ordinary":
                            self.assertEqual(row["radio_commands"], 0)

    def test_signed_upgrade_skip_then_confirmation(self):
        old = release.version(release.TARGET)
        current = portable.VERSION
        for run in self.runs("managed"):
            cycle = run["upgrade"]
            self.assertTrue(cycle["previous_preserved"] and cycle["nvme_unchanged"])
            self.assertEqual(cycle["nvme_write_or_discard_attempts"], 0)
            self.assertEqual(cycle["retries"], 0)
            self.assertEqual(
                [
                    (row["version"], row["slot"], row["kind"], row["operation"])
                    for row in cycle["boots"]
                ],
                [
                    (old, 1, build.KEEP, "stage"),
                    (current, 0, build.TRIAL, "skip"),
                    (old, 1, build.KEEP, "stage"),
                    (current, 0, build.TRIAL, "confirm"),
                    (current, 0, build.KEEP, "inspect"),
                ],
            )
            for i, row in enumerate(cycle["boots"]):
                self.assertEqual(row["guest_reset"], bool(i))
                self.assertEqual(
                    (row["service"], row["service_header_sha256"]),
                    (operator.PORTABLE_VERSION, operator.PORTABLE_PROGRAM)
                    if row["version"] == current
                    else (operator.VERSION, operator.PROGRAM),
                )
                if row["operation"] == "stage":
                    self.assertGreater(row["changed_bytes_sent"], 0)
                    self.assertLess(row["changed_bytes_sent"], row["done"])
                if row["operation"] == "confirm":
                    self.assertEqual(row["changed_bytes_sent"], 0)
