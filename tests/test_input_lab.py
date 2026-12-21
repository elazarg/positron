"""Cold-start pointing trial, rehearsal checks and reversible file switch."""

import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from bench.input_lab import build, volume
from bench.portable_boot.guest import WRITES
from tools import build_x86, kloc, portable, x86_media

ROOT = build_x86.ROOT
RESULTS = ROOT / "bench/results/input-lab"


@unittest.skipUnless(shutil.which("cc"), "C compiler")
class Native(unittest.TestCase):
    def exercise(self, test):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "test"
            lab = ROOT / "bench/input_lab"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    lab,
                    "-I",
                    portable.CORE,
                    "-I",
                    portable.ADAPTER,
                    ROOT / "tests/native" / (test + ".c"),
                    lab / "layout.c",
                    lab / "learn.c",
                    portable.ADAPTER / "bus.c",
                    "-o",
                    binary,
                ],
                check=True,
            )
            subprocess.run([binary], check=True, timeout=20)

    def test_256_shuffled_unlabelled_layouts_and_refusals(self):
        self.exercise("input_lab")

    def test_firmware_controls_and_lost_edges(self):
        self.exercise("input_lab_source")


class Kit(unittest.TestCase):
    def test_snapshot_has_no_other_sources_or_examples(self):
        files = build.snapshot()
        self.assertEqual(len(files), len(build.INPUTS))
        self.assertTrue(all(Path(p).suffix in (".c", ".h") for p in files))
        self.assertTrue(
            all(
                p.startswith(
                    ("bench/input_lab/", "gate/x86/portable/", "worlds/portable/")
                )
                or p in ("gate/x86/boot.h", "gate/x86/draw.h")
                for p in files
            )
        )
        for term in (
            "predator",
            "thinkpad",
            "06cb",
            "cd41",
            "synaptics",
            "ph315",
            "acer",
            "logitech",
        ):
            self.assertNotIn(term, b"\n".join(files.values()).decode().lower())
        self.assertFalse(
            set(files) & {"gate/x86/portable/mouse.c", "bench/input_lab/fixture.c"}
        )
        for extra in (
            "samples.bin",
            "bench/input_lab/fixture.c",
            "gate/x86/touch/boot/profiles.c",
        ):
            with self.assertRaisesRegex(ValueError, "Unexpected input"):
                build.assemble({**files, extra: b""})
        with self.assertRaisesRegex(ValueError, "Unexpected input"):
            build.assemble({})

    @unittest.skipUnless(
        shutil.which(build_x86.compiler()) and shutil.which(build_x86.linker()[0]),
        "EFI compiler and linker",
    )
    def test_rebuild_from_just_the_allowlist(self):
        files, image, kit, record = build.distribution()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, data in build.snapshot().items():
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
            # No results, native packages, fixture, samples or model directory.
            self.assertEqual(build.distribution(root), (files, image, kit, record))
        self.assertEqual(set(files), {x86_media.PATH, portable.MOUSE})
        with zipfile.ZipFile(BytesIO(kit)) as z:
            self.assertEqual(z.namelist(), list(files))
            for name, data in files.items():
                self.assertEqual(z.read(name), data)
        self.assertEqual(record["pins"]["native_bytes"], 0)
        self.assertEqual(record["pins"]["mouse"], build.digest(files[portable.MOUSE]))
        self.assertIn(bytes.fromhex(record["pins"]["mouse"]), files[x86_media.PATH])
        self.assertNotIn(b"NATIVE  DRV", image)
        for k in ("workspace", "lab"):
            self.assertLessEqual(record["lines"][k], kloc.BUDGETS["stage1"])
        with self.assertRaises(ValueError):
            build.media({**files, portable.NATIVE: b"another app"})


class Switch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.disk = root / "disk"
        self.backup = root / "private"
        self.study = {k: b"study " + k.encode() for k in volume.STUDY}
        self.original = {k: b"paired " + k.encode() for k in volume.PAIR}
        for k, data in self.original.items():
            p = self.disk / k
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_bytes(data)
        self.other = self.disk / "System Volume Information" / "metadata"
        self.other.parent.mkdir()
        self.other.write_bytes(b"keep")
        self.ident = self.enterContext(
            patch.object(volume, "volume_id", return_value="test")
        )
        self.enterContext(patch.object(volume.media, "readback", Path.read_bytes))
        self.enterContext(patch("builtins.print"))

    def install(self):
        volume.switch(self.disk, self.backup, self.study)

    def restore(self):
        volume.switch(self.disk, self.backup)

    def check_original(self):
        self.assertEqual(
            {k: p.read_bytes() for k, p in volume.paths(self.disk).items()},
            self.original,
        )
        self.assertEqual(self.other.read_bytes(), b"keep")

    def test_switch_and_restore(self):
        self.install()
        self.assertEqual(self.backup.stat().st_mode & 0o077, 0)
        self.assertEqual(volume.read_study(self.disk, self.study), self.study)
        self.assertFalse((self.disk / "EFI/POSITRON").exists())
        self.assertEqual(self.other.read_bytes(), b"keep")
        self.restore()
        self.check_original()

    def test_cannot_overwrite_an_unknown_volume_or_an_existing_backup(self):
        stray = self.disk / "ELSE.DRV"
        stray.write_bytes(b"other")
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(stray.read_bytes(), b"other")
        stray.unlink()
        self.backup.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            self.install()
        self.check_original()
        with self.assertRaises(ValueError):
            volume.switch(self.disk, self.disk / "private", self.study)

    def test_restore_declines_changed_volume_backup_and_unexpected_files(self):
        self.install()
        self.ident.return_value = "other"
        with self.assertRaises(ValueError):
            self.restore()
        self.ident.return_value = "test"
        p = self.disk / portable.MOUSE
        p.write_bytes(b"another study")
        with self.assertRaises(ValueError):
            self.restore()
        with self.assertRaises(ValueError):
            volume.read_study(self.disk, self.study)
        p.write_bytes(self.study[portable.MOUSE])
        p = self.disk / portable.NATIVE
        p.write_bytes(b"some package")
        with self.assertRaises(ValueError):
            volume.read_study(self.disk, self.study)
        with self.assertRaises(ValueError):
            self.restore()
        p.unlink()
        (self.backup / portable.NATIVE).write_bytes(b"bad backup")
        with self.assertRaises(ValueError):
            self.restore()
        self.assertEqual(volume.read_study(self.disk, self.study), self.study)

    def test_resume_after_interrupted_install(self):
        write = volume.media.replace

        def interrupt(p, data):
            if p.name == "BOOTX64.EFI":
                raise OSError("stop before switch")
            write(p, data)

        with (
            patch.object(volume.media, "replace", interrupt),
            self.assertRaises(OSError),
        ):
            self.install()
        self.restore()
        self.check_original()


class Evidence(unittest.TestCase):
    def test_guest_and_readback_are_the_same_untrained_build(self):
        runs = json.loads((RESULTS / "rehearsal.json").read_text())
        copied = json.loads((RESULTS / "readback.json").read_text())
        manifest = runs["manifest"]
        self.assertEqual(manifest, copied["manifest"])
        self.assertEqual(manifest["version"], build.VERSION)
        self.assertEqual(manifest["inputs"], volume.summary(build.snapshot()))
        self.assertEqual(
            manifest["pins"],
            {"mouse": manifest["files"][portable.MOUSE]["sha256"], "native_bytes": 0},
        )
        self.assertEqual(set(manifest["files"]), volume.STUDY)
        self.assertEqual(runs["source"], "build")
        self.assertEqual(copied["source"], "readback")
        for data in (runs, copied):
            self.assertEqual(set(data["runs"]), {"kvm", "tcg"})
            for rows in data["runs"].values():
                for row in rows:
                    self.assertIs(row["unchanged"], True)
                    self.assertEqual(
                        row["initial"]["internal"], row["drives"]["internal"]
                    )
                    self.assertGreater(row["initial"]["stick"]["rd_bytes"], 0)
                    for name in ("stick", "internal"):
                        self.assertFalse(
                            any(row["drives"][name][key] for key in WRITES)
                        )
        for accel, rows in runs["runs"].items():
            self.assertEqual(
                [row["case"] for row in rows],
                ["usb", "synthetic-pad", "controls", "absent", "damaged"],
            )
            usb, pad, controls, absent, damaged = rows
            self.assertEqual(copied["runs"][accel], [usb])
            self.assertEqual(usb["image_sha256"], manifest["image_sha256"])
            self.assertEqual(controls["image_sha256"], manifest["image_sha256"])
            self.assertNotEqual(pad["image_sha256"], manifest["image_sha256"])
            self.assertEqual(usb["result"]["fields"], ["8 / 8", "16 / 8", "0 / 1"])
            self.assertEqual(usb["result"]["counts"], [0, 5, 5, 4, 0, 5, 5, 6])
            self.assertEqual(pad["result"]["fields"], ["31 / 12", "19 / 12", "16 / 1"])
            self.assertEqual(pad["result"]["counts"], [0, 5, 5, 4, 3, 5, 5, 7])
            self.assertEqual(pad["result"]["repeated_quick_clicks"], "rejected")
            self.assertEqual(pad["result"]["longer_hold"], "passed")
            for row in (usb, pad):
                self.assertIs(row["result"]["inverted_y"], row is pad)
                self.assertEqual(row["result"]["selected"], "PROCESSOR")
                self.assertIs(row["result"]["note_retained"], True)
            for key in ("two_mice", "swapped", "removed_while_pressed"):
                self.assertEqual(controls["result"][key], "rejected")
            self.assertEqual(controls["result"]["empty_firmware_controls"], 2)
            self.assertEqual(controls["result"]["missing"], "unavailable")
            self.assertEqual(absent["result"]["driver"], "Not installed")
            self.assertEqual(damaged["result"]["driver"], "File check failed")
            for row in (absent, damaged):
                self.assertEqual(row["result"]["native"], "absent")
                self.assertEqual(row["result"]["edit"], "ok")
