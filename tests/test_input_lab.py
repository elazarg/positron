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
from uuid import UUID

from bench.input_lab import build, volume
from bench.portable_boot.guest import WRITES
from tests.git_history import require_revision
from tools import build_x86, kloc, portable, x86_media

ROOT = build_x86.ROOT
RESULTS = ROOT / "bench/results/input-lab"
CURRENT = RESULTS / "v0.13.8"
MONITORED = "6572cb9077e234061201c3860f1f47d9d78a2e8d"
FIRST = "2244d255c1c25b0268116bf9eaf398de99ca880b"
FIXED = "3d2c7904da5d1671250edce2a8563bddd4baf71a"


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
                    lab / "metadata.c",
                    lab / "handoff.c",
                    lab / "optical.c",
                    portable.ADAPTER / "bus.c",
                    "-o",
                    binary,
                ],
                check=True,
            )
            subprocess.run([binary], check=True, timeout=20)

    def test_256_shuffled_unlabelled_layouts_and_refusals(self):
        self.exercise("input_lab")

    def test_ambiguous_axes_and_three_field_replay(self):
        self.exercise("input_sweeps")

    def test_firmware_controls_and_lost_edges(self):
        self.exercise("input_lab_source")
        self.exercise("input_lab_monitor")

    def test_mouse_handoff_and_restoration(self):
        self.exercise("input_lab_handoff")

    def test_firmware_radio_events(self):
        self.exercise("input_radio")


class Kit(unittest.TestCase):
    def test_display_renderer_is_charged_to_the_panel(self):
        host, module = build.image_sources()
        optical = "bench/input_lab/optical.c"
        self.assertIn(optical, module)
        self.assertNotIn(optical, host)
        old_host, old_module = build.image_sources("v0.13.13-lab")
        self.assertEqual(set(host + module), set(old_host + old_module))
        self.assertNotIn(optical, old_module)
        self.assertEqual(old_host[-2:], (optical, "bench/input_lab/observer.c"))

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
        # The earlier observer wrote a whole QR grid to the second callback's
        # output. Both sides must use a distinct identifier for a frame.
        for binary in files.values():
            self.assertIn(UUID("97b384bc-e7bb-4efb-81f8-ddf5796739eb").bytes_le, binary)
            self.assertNotIn(
                UUID("7a70802c-2a4c-4e55-92c4-197b511d738f").bytes_le, binary
            )
        for k in ("workspace", "lab", "provider"):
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

    def test_interrupted_inventory_rename_can_be_retried(self):
        self.install()
        inventory = self.backup / volume.SEAL
        old = inventory.read_bytes()
        new = json.loads(old) | {"pending": volume.summary(self.study)}
        with (
            patch.object(volume.os, "replace", side_effect=OSError("cut")),
            self.assertRaises(OSError),
        ):
            volume.reseal(self.backup, new)
        self.assertEqual(inventory.read_bytes(), old)
        pending = self.backup / volume.NEXT
        pending.write_bytes(b"{")
        volume.reseal(self.backup, new)
        self.assertEqual(json.loads(inventory.read_bytes()), new)
        self.assertFalse(pending.exists())

    def test_another_inventory_writer_or_link_cannot_replace_the_backup(self):
        self.install()
        pending = self.backup / volume.NEXT
        original = (self.backup / volume.SEAL).read_bytes()
        replace = volume.os.replace

        def writer(source, dest):
            with self.assertRaises(BlockingIOError):
                volume.reseal(self.backup, {})
            replace(source, dest)

        with patch.object(volume.os, "replace", writer):
            volume.reseal(self.backup, json.loads(original))
        pending.symlink_to(self.other)
        with self.assertRaisesRegex(ValueError, "temporary inventory"):
            volume.reseal(self.backup, {})
        self.assertTrue(pending.is_symlink())
        self.assertEqual(self.other.read_bytes(), b"keep")
        self.assertEqual((self.backup / volume.SEAL).read_bytes(), original)

    def test_switch_and_restore(self):
        self.install()
        self.assertEqual(self.backup.stat().st_mode & 0o077, 0)
        self.assertEqual(volume.read_study(self.disk, self.study), self.study)
        self.assertFalse((self.disk / "EFI/POSITRON").exists())
        self.assertEqual(self.other.read_bytes(), b"keep")
        self.restore()
        self.check_original()

    def test_update_and_restore_original(self):
        self.install()
        for suffix in (b"v2", b"v3"):
            new = {k: v + suffix for k, v in self.study.items()}
            volume.switch(self.disk, self.backup, new, update=True)
            self.assertEqual(volume.read_study(self.disk, new), new)
        self.restore()
        self.check_original()

    def test_radio_update_and_return_to_control(self):
        from bench.input_radio import provision

        self.install()
        controller = self.disk.parent / "private-key"
        wrapped = {**self.study, volume.BOOT: b"with observer"}
        for update in (True, False):
            self.assertEqual(
                provision.deploy(
                    self.disk, self.backup, controller, wrapped, update=update
                ),
                wrapped,
            )
        self.assertEqual(controller.stat().st_mode & 0o077, 0)
        self.assertEqual(
            (self.disk / volume.TRACE_KEY).read_bytes(), controller.read_bytes()
        )
        self.assertEqual(set(volume.paths(self.disk)), volume.ASSISTED)
        self.assertFalse((self.backup / volume.TRACE_KEY).exists())
        with self.assertRaises(ValueError):
            volume.read_study(self.disk, wrapped)
        volume.switch(self.disk, self.backup, self.study, update=True)
        self.assertEqual(volume.read_study(self.disk, self.study), self.study)
        self.restore()
        self.check_original()

    def test_interrupted_observer_update_can_restore(self):
        self.install()
        update = {
            **self.study,
            volume.BOOT: b"radio",
            volume.TRACE_KEY: bytes(range(16)),
        }
        write = volume.media.replace

        def interrupt(p, data):
            if p.name == "BOOTX64.EFI":
                raise OSError("interrupted")
            write(p, data)

        with (
            patch.object(volume.media, "replace", interrupt),
            self.assertRaises(OSError),
        ):
            volume.switch(self.disk, self.backup, update, update=True)
        key = self.disk / volume.TRACE_KEY
        self.assertTrue(key.exists())
        key.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.restore()
        key.write_bytes(update[volume.TRACE_KEY])
        self.restore()
        self.check_original()

    def test_observer_refuses_to_share_a_dashboard_key(self):
        root = bytes(range(16))
        (self.disk / "EFI/POSITRON/AUDIO.KEY").write_bytes(root)
        self.install()
        for key in (root, bytes(16), b"", root + b"x"):
            with self.assertRaises(ValueError):
                volume.switch(
                    self.disk,
                    self.backup,
                    {**self.study, volume.TRACE_KEY: key},
                    update=True,
                )
        self.assertEqual(volume.read_study(self.disk, self.study), self.study)

    def test_update_requires_a_complete_matching_kit(self):
        self.install()
        self.ident.return_value = "elsewhere"
        with self.assertRaises(ValueError):
            volume.switch(self.disk, self.backup, self.study, update=True)
        self.ident.return_value = "test"
        (self.disk / portable.MOUSE).unlink()
        with self.assertRaises(ValueError):
            volume.switch(self.disk, self.backup, self.study, update=True)
        self.restore()
        self.check_original()

    def test_restore_after_interrupted_update(self):
        self.install()
        new = {k: v + b"new" for k, v in self.study.items()}
        write = volume.media.replace

        def interrupt(p, data):
            if p.name == "BOOTX64.EFI":
                raise OSError("interrupt")
            write(p, data)

        with (
            patch.object(volume.media, "replace", interrupt),
            self.assertRaises(OSError),
        ):
            volume.switch(self.disk, self.backup, new, update=True)
        self.assertEqual((self.disk / portable.MOUSE).read_bytes(), new[portable.MOUSE])
        with self.assertRaises(ValueError):
            volume.switch(self.disk, self.backup, new, update=True)
        (self.backup / volume.NEXT).write_text("incomplete journal")
        self.restore()
        self.check_original()
        self.assertFalse((self.backup / volume.NEXT).exists())
        restored = json.loads((self.backup / volume.SEAL).read_text())
        self.assertNotIn("pending", restored)
        self.assertEqual(restored["original"], restored["study"])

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
    def test_first_trial_matches_its_own_inputs(self):
        require_revision(self, FIRST)
        earlier = json.loads((RESULTS / "rehearsal.json").read_text())["manifest"]
        self.assertEqual(len(earlier["inputs"]), 21)
        inputs = {
            name: subprocess.check_output(
                ["git", "cat-file", "blob", FIRST + ":" + name], cwd=ROOT
            )
            for name in earlier["inputs"]
        }
        self.check_evidence(RESULTS, "v0.13.7-lab", inputs)

    def test_guest_and_readback_are_the_same_untrained_build(self):
        # v0.13.16-lab changes the calibration rule. Check the exact
        # v0.13.15-lab control that still ran the initial estimator.
        require_revision(self, FIXED)
        inputs = {
            name: subprocess.check_output(
                ["git", "cat-file", "blob", FIXED + ":" + name], cwd=ROOT
            )
            for name in build.INPUTS
        }
        fixed = json.loads((RESULTS / "v0.13.15/control.json").read_text())["manifest"]
        self.assertEqual(fixed["inputs"], volume.summary(inputs))
        self.assertEqual(
            build.snapshot()["bench/input_lab/layout.c"],
            inputs["bench/input_lab/layout.c"],
        )
        earlier = json.loads((RESULTS / "rehearsal.json").read_text())["manifest"]
        for path in (
            "bench/input_lab/learn.c",
            "bench/input_lab/layout.c",
            "bench/input_lab/trial.h",
        ):
            self.assertEqual(build.digest(inputs[path]), earlier["inputs"][path])
        require_revision(self, MONITORED)
        original = {
            name: subprocess.check_output(
                ["git", "cat-file", "blob", MONITORED + ":" + name], cwd=ROOT
            )
            for name in inputs
            if Path(name).name not in {"handoff.c", "attach.c", "access.h"}
        }
        for name in ("learn.c", "layout.c", "trial.h"):
            path = "bench/input_lab/" + name
            self.assertEqual(inputs[path], original[path])
        self.check_evidence(CURRENT, "v0.13.8-lab", original)

    def check_evidence(self, folder, version, inputs):
        runs = json.loads((folder / "rehearsal.json").read_text())
        copied = json.loads((folder / "readback.json").read_text())
        manifest = runs["manifest"]
        self.assertEqual(manifest, copied["manifest"])
        self.assertEqual(manifest["version"], version)
        self.assertEqual(manifest["inputs"], volume.summary(inputs))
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
                ["usb", "synthetic-pad", "controls", "absent", "damaged"]
                + (["monitor"] if folder == CURRENT else []),
            )
            usb, pad, controls, absent, damaged = rows[:5]
            if folder == CURRENT:
                link = rows[5]["result"]
                self.assertEqual(rows[5]["image_sha256"], manifest["image_sha256"])
                self.assertEqual(link["verdict"], "passed")
                self.assertEqual(link["replay"], "matched")
                self.assertEqual(link["samples"], 30)
                self.assertEqual(link["matched_bytes"], 633)
                self.assertTrue(link["opt_in"] and link["local_stop"])
                self.assertEqual(link["unplug"], "recovered")
                self.assertEqual(link["bad_commands"], 5)
                self.assertGreater(link["timeouts"], 0)
                self.assertGreater(link["frames"], 8)
                self.assertEqual(pad["result"]["owned_usb"], "open_denied")
                self.assertEqual(pad["result"]["matched_catalog_records"], 2)
                for row in (usb, pad):
                    record = row["result"]
                    self.assertEqual(record["trace"]["replay"], "matched")
                    self.assertEqual(record["trace"]["samples"], sum(record["counts"]))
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
