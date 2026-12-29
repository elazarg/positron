"""Portable workspace, simulated firmware, packaging and recorded observations."""

import json
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
import zipfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bench.boot_cycle import operator
from bench.portable_boot import firmware
from bench.portable_boot import kit as copied
from bench.portable_boot.__main__ import PROFILES
from bench.portable_boot.guest import BOARDS, WRITES
from bench.portable_boot.observe import Screen
from bench.portable_boot.upgrade import consumed
from harness.worlds import portable as preview
from tests.test_x86_media import loader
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
                    for unit in (
                        "discover",
                        "graphics",
                        "text",
                        "mouse",
                        "bus",
                        "checksum",
                    )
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
    def test_tablet_fixture_distinguishes_empty_polls_from_errors(self):
        self.exercise("portable_tablet", firmware=True)

    @unittest.skipUnless(X64, "x86-64 CPUID")
    def test_driver_reader_uses_only_its_own_volume_and_matching_images(self):
        self.exercise("portable_media", firmware=True)

    @unittest.skipUnless(X64, "x86-64 CPUID")
    def test_optional_mouse_and_laptop_profile_decisions(self):
        self.exercise("portable_usb", firmware=True)


class Kit(unittest.TestCase):
    def test_only_the_historical_handoff_needs_the_pinned_commit(self):
        for error in (FileNotFoundError(), subprocess.CalledProcessError(128, "git")):
            with patch.object(
                portable.subprocess, "check_output", side_effect=error
            ) as git:
                self.assertIn("worlds/portable/desktop.c", portable.inputs())
                git.assert_not_called()
                with self.assertRaisesRegex(
                    ValueError, f"git fetch --no-tags origin {portable.LEGACY_COMMIT}"
                ):
                    portable.inputs(laptops=True)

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

    def test_kit_contains_only_application_mouse_and_guide(self):
        app = b"A synthetic program for the archive test"
        kit = portable.archive(app, b"mouse")
        self.assertEqual(kit, portable.archive(app, b"mouse"))
        with zipfile.ZipFile(BytesIO(kit)) as data:
            self.assertEqual(
                data.namelist(),
                ["EFI/BOOT/BOOTX64.EFI", "EFI/BOOT/MOUSE.DRV", "START-HERE.txt"],
            )
            self.assertEqual(data.read(x86_media.PATH), app)
            self.assertIn(b"RAM", data.read("START-HERE.txt"))

    def test_copy_requires_current_intact_archive(self):
        app = b"Example"
        kit = portable.archive(app, b"mouse")
        self.assertEqual(copied.contents(kit, app, b"mouse")[x86_media.PATH], app)
        for other in (kit[:-1], kit + b"extra", portable.archive(b"Older", b"mouse")):
            with self.subTest(size=len(other)), self.assertRaises(ValueError):
                copied.contents(other, app, b"mouse")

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
            self.assertEqual(record["version"], portable.LEGACY)
            self.assertEqual(
                record["inputs"],
                {
                    path: sha256(data).hexdigest()
                    for path, data in portable.inputs(laptops=mode, legacy=True).items()
                },
            )
            self.assertEqual(
                record["lines"], portable.line_count(laptops=mode, legacy=True)
            )
            self.assertLessEqual(record["lines"], kloc.BUDGETS["stage1"])
        self.assertFalse(
            any("/touch/" in name or "/ble/" in name for name in plain["inputs"])
        )
        self.assertEqual(
            plain["kit"]["name"], f"positron-portable-{portable.LEGACY}.zip"
        )
        self.assertEqual(plain["media"]["path"], x86_media.PATH)
        for name in ("efi_sha256", "efi_bytes"):
            self.assertEqual(plain[name], plain["media"][name])
        self.assertNotEqual(plain["efi_sha256"], extra["efi_sha256"])
        self.assertEqual(extra["efi_sha256"], managed["inputs"]["portable"])
        with self.assertRaises(ValueError):
            build.footprint(managed | {"portable": plain})


class Storage(unittest.TestCase):
    def test_only_the_trial_header_and_fat_timestamps_may_change(self):
        entry = x86_media.ROOT_LBA * x86_media.SECTOR + 64
        start = entry + 2048
        previous = bytearray(start + 4096)
        previous[entry : entry + 11] = b"POSBOOT UPD"
        previous[start + 512 : start + 520] = b"POSBOOT1"
        after = bytearray(previous)
        after[start + 512 : start + 1024] = bytes(512)
        today = ((2026 - 1980) << 9) | (12 << 5) | 21
        struct.pack_into("<H2xHH", after, entry + 18, today, 10 << 11, today)
        consumed(previous, after, start)
        for offset in (
            entry + 18,
            entry + 20,
            entry + 21,
            entry + 24,
            entry + 26,
            entry + 29,
            start + 512,
            start + 1024,
        ):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                bad = bytearray(after)
                bad[offset] ^= 1
                consumed(previous, bad, start)
        struct.pack_into("<H", after, entry + 22, 25 << 11)
        with self.assertRaises(ValueError):
            consumed(previous, after, start)

    def test_separate_driver_file_is_covered_by_disk_verification(self):
        app = loader()
        driver = bytearray(app)
        struct.pack_into("<H", driver, 152 + 68, 11)
        x86_media._check_loader(driver, boot_driver=True)
        with self.assertRaises(ValueError):
            x86_media._check_loader(driver)
        with self.assertRaises(ValueError):
            x86_media._check_loader(app, boot_driver=True)
        drivers = [(portable.MOUSE_FILE, bytes(driver))]
        disk = x86_media.build(app, drivers=drivers)
        self.assertEqual(
            x86_media.verify(disk, drivers=drivers)["efi_sha256"],
            sha256(app).hexdigest(),
        )
        with self.assertRaises(ValueError):
            x86_media.verify(disk)
        driver[-1] ^= 1
        with self.assertRaises(ValueError):
            x86_media.verify(disk, drivers=[(portable.MOUSE_FILE, driver)])
        for entries in (
            drivers * 2,
            [(b"OTHER   DRV", app)],
            [(portable.NATIVE_FILE, b"")],
        ):
            with self.assertRaises(ValueError):
                x86_media.build(app, drivers=entries)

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


class BootChecks:
    def test_fat32_copies_booted_the_recorded_kit(self):
        copy = json.loads((self.path / "kit.json").read_text())
        original = json.loads((self.path / "portable.json").read_text())
        for field in ("version", "kit", "efi_sha256"):
            self.assertEqual(copy[field], original[field])
        self.assertEqual(tuple(copy["files"]), self.kit_files)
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
        data = json.loads((self.path / f"{name}.json").read_text())
        self.assertEqual(data["version"], self.version)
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


class Standalone(BootChecks):
    path = RESULTS
    version = portable.LEGACY
    kit_files = (x86_media.PATH, "START-HERE.txt")

    def test_firmware_activity_and_empty_disk_controls(self):
        data = json.loads((self.path / "firmware.json").read_text())
        original = json.loads((self.path / "portable.json").read_text())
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


class Recorded(Standalone, unittest.TestCase):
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
                    self.assertEqual(row["version_in_pixels"], portable.LEGACY)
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
        current = portable.LEGACY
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


class Portable138(BootChecks, unittest.TestCase):
    version = "v0.13.8"
    path = RESULTS / version
    kit_files = copied.NAMES


class Current(BootChecks, unittest.TestCase):
    version = portable.VERSION
    path = RESULTS / version
    kit_files = copied.NAMES

    def test_current_inputs_budget_and_no_board_or_pairing_files(self):
        record = json.loads((self.path / "portable.json").read_text())
        files = portable.inputs()
        self.assertEqual(
            record["inputs"], {n: sha256(b).hexdigest() for n, b in files.items()}
        )
        self.assertFalse(any("/touch/" in name or "/ble/" in name for name in files))
        self.assertFalse(record["laptop_handoff"])
        self.assertEqual(list(record["drivers"]), [portable.MOUSE])
        self.assertEqual(record["kit"]["name"], portable.ARCHIVE)
        self.assertEqual(record["efi_sha256"], record["media"]["efi_sha256"])
        counts = portable.footprint(files)
        self.assertEqual(counts, record["line_counts"])
        self.assertEqual(
            counts["workspace"] + counts["mouse"] - counts["shared"], record["lines"]
        )
        self.assertEqual(counts["distinct"], portable.line_count())
        for size in (counts["distinct"], build.driver_lines()):
            self.assertLessEqual(size, kloc.BUDGETS["stage1"])
        for run in record["runs"]:
            for boot in run["boots"]:
                self.assertIs(boot["drivers_view"], True)


class DriverFiles(Standalone, unittest.TestCase):
    version = "v0.13.6"
    path = RESULTS / version
    kit_files = copied.NAMES

    def load(self, name):
        record = json.loads((self.path / f"{name}.json").read_text())
        self.assertEqual(record["version"], self.version)
        self.assertEqual([r["accelerator"] for r in record["runs"]], ["kvm", "tcg"])
        return record

    def test_builds_with_both_compilers_cover_the_same_guest_cases(self):
        original = self.load("portable")
        current = json.loads((self.path / "clang21.json").read_text())
        older = self.load("clang18")
        self.assertEqual(older["inputs"], current["inputs"])
        self.assertEqual(older["line_counts"], current["line_counts"])
        self.assertEqual(older["runs"], original["runs"])
        self.assertEqual(older["media"]["efi_sha256"], older["efi_sha256"])
        self.assertEqual(list(older["drivers"]), [portable.MOUSE])
        # All shipped files from the reference toolchain must stay byte-identical.
        for field in ("version", "efi_bytes", "efi_sha256", "kit", "media", "drivers"):
            self.assertEqual(current[field], original[field], field)
        self.assertEqual(set(original["inputs"]), set(current["inputs"]))
        self.assertEqual(
            [
                path
                for path, sha in current["inputs"].items()
                if original["inputs"][path] != sha
            ],
            ["gate/x86/portable/main.c"],
        )

    def test_checksum_is_the_frozen_receiver_implementation(self):
        source = (portable.ADAPTER / "checksum.c").read_text()
        self.assertEqual(
            source[source.index("static u32 rotate") :].strip(),
            build.shared_sha()[build.shared_sha().index("static u32 rotate") :].strip(),
        )

    def test_stick_readback_and_disposable_signed_package(self):
        readback = self.load("readback")
        synthetic = self.load("drivers")
        self.assertEqual(readback["source"], "readback")
        self.assertEqual(synthetic["source"], "synthetic")
        names = [
            "Predator",
            "ThinkPad",
            "wrong-port",
            "ordinary",
            "no-files",
            "damaged",
            "active-mouse",
            "missing-dashboard",
        ]
        for actual, simulated in zip(readback["runs"], synthetic["runs"], strict=True):
            rows = simulated["boots"]
            self.assertEqual([r["case"] for r in rows], names)
            self.assertEqual(actual["boots"], rows[:6])
            for row in rows:
                self.assertIs(row["disks_unchanged"], True)
                if row["case"] in names[3:6]:
                    self.assertTrue(row["note_retained"])
                else:
                    self.assertTrue(
                        row["idle_portable"] and row["cancel_retained_note"]
                    )
                    self.assertEqual(row["radio_commands_before_switch"], 0)
                if row["case"] in ("Predator", "ThinkPad", "active-mouse"):
                    self.assertEqual(row["generation"], 13)
                    self.assertEqual(row["version"], release.version(release.TARGET))
                    self.assertTrue(row["tab"])
                    self.assertEqual(row["retries"], 0)
                else:
                    self.assertNotIn("version", row)
            self.assertEqual(
                [r["pack"] for r in rows[3:6]],
                ["No hardware match", "Not installed", "File check failed"],
            )
            self.assertEqual(
                [r["mouse"] for r in rows[3:6]],
                ["Available", "Not installed", "File check failed"],
            )
            self.assertTrue(rows[6]["click_confirmed"])
            self.assertTrue(rows[7]["failed_switch_retained_note"])

    def test_trial_survives_until_explicit_native_switch(self):
        current = self.load("cycle")
        self.assertEqual(current["source"], "synthetic cycle")
        original = json.loads((RESULTS / "managed.json").read_text())
        for run, previous in zip(current["runs"], original["runs"], strict=True):
            self.assertEqual(run["accelerator"], previous["accelerator"])
            self.assertTrue(run["previous_preserved"] and run["nvme_unchanged"])
            self.assertEqual(run["retries"], 0)
            self.assertEqual(run["nvme_write_or_discard_attempts"], 0)
            old = previous["upgrade"]["boots"]
            self.assertEqual(len(run["boots"]), 5)
            for row, expected in zip(run["boots"], old, strict=True):
                self.assertIs(row["portable_first"], True)
                self.assertIs(row["unchanged_until_switch"], True)
                self.assertIs(row["trial_consumed"], row["kind"] == build.TRIAL)
                self.assertEqual({key: row[key] for key in expected}, expected)
