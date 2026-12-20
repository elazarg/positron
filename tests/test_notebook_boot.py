"""Reconstruct the cold-boot inputs and check the published QEMU matrix."""

import itertools
import json
import platform
import shutil
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from bench import notebook_boot
from bench.operator import note_image
from tests.git_history import require_revision
from tools import (
    build_x86,
    kloc,
    live_x86,
    mouse_bytes,
    touch_boot,
    touch_observer,
    touch_receiver,
    touch_startup,
)

ARCHIVE = build_x86.ROOT / "bench/results/workspace/notebook-boot.json"
NATIVE = build_x86.ROOT / "tests/native"


def digest(content):
    return sha256(content).hexdigest()


def input_test(work, flags=(), *, generation=note_image.GENERATION, desktop=None):
    if desktop is None:
        start = (build_x86.SOURCE / "touch/startup.c").read_text()
        (work / "startup.c").write_text(note_image.startup(start, generation))
    else:
        (work / "startup.c").write_bytes(desktop)
        flags = (*flags, "-DDESKTOP")
    shutil.copy(NATIVE / "touch_startup.c", work / "session.c")
    shutil.copy(NATIVE / "note_probe.h", work / "probe.h")
    exe = work / "start"
    subprocess.run(
        [
            "cc",
            "-std=c11",
            "-O2",
            *flags,
            f"-DDASHBOARD={generation}",
            "-I",
            work,
            "-I",
            build_x86.SOURCE,
            "-I",
            build_x86.SOURCE / "touch",
            NATIVE / "touch_boot.c",
            touch_boot.ROOT / "initial.c",
            "-o",
            exe,
        ],
        check=True,
    )
    subprocess.run([exe], check=True)


class NotebookBoot(unittest.TestCase):
    archive = ARCHIVE
    generation = note_image.GENERATION

    @unittest.skipUnless(
        platform.machine().lower() in ("x86_64", "amd64") and shutil.which("cc"),
        "x86 C compiler",
    )
    def test_touch_startup_and_keyboard_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_test(Path(tmp), generation=self.generation)

    def test_measured_sources_and_budget(self):
        build = json.loads(self.archive.read_bytes())["build"]
        self.assertEqual(build["base"], touch_observer.PRELOAD_SOURCE)
        self.assertNotIn(build["receiver"], touch_observer.DASHBOARD_RECEIVERS)
        self.assertEqual(build["receiver"], build_x86.source_id(build["inputs"]))
        self.assertEqual(build["generation"], self.generation)
        self.assertEqual(build["mouse_sha256"], digest(mouse_bytes.mouse_bytes()))
        self.assertLessEqual(build["lines"]["total"], kloc.BUDGETS["stage2"])
        self.assertEqual(build["bank_bytes"], live_x86.BANK)
        text, data = build["layout"][".text"], build["layout"][".data"]
        self.assertEqual(text["offset"], 0)
        self.assertLessEqual(text["bytes"], data["offset"])
        self.assertGreater(data["bytes"], 0)
        self.assertLessEqual(data["offset"] + data["bytes"], live_x86.BANK)

    def test_historical_sources(self):
        require_revision(self, touch_receiver.RECEIVER)
        build = json.loads(self.archive.read_bytes())["build"]
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            touch_receiver.source_tree(work)
            touch_startup.configure(work, preload=True)
            boot, app = note_image.sources(work, self.generation)
            for name in (
                "touch/session.c",
                "touch/transition.h",
                "touch/verify.h",
                "touch/drive.c",
                "touch/preload.h",
            ):
                expected = (work / "source" / name).read_bytes()
                if (
                    self.generation == note_image.SHARED
                    and name == "touch/transition.h"
                ):
                    self.assertEqual(expected.count(b"live.generation == 13"), 1)
                    expected = expected.replace(
                        b"live.generation == 13", b"live.generation == 17"
                    )
                self.assertEqual(boot[name], expected)
        self.assertEqual(
            build["runtime_sources"], {name: digest(data) for name, data in app.items()}
        )
        for name, data in boot.items():
            self.assertEqual(build["inputs"][name], digest(data), name)
        self.assertEqual(build["lines"], touch_boot.line_count(boot, app))
        with self.assertRaisesRegex(ValueError, "4,000"):
            touch_boot.line_count(boot, app | {"overflow.c": b"int excess;\n" * 50})

    def test_layouts_match_the_recording(self):
        inputs = json.loads(self.archive.read_bytes())["build"]["inputs"]
        for which, pad, thinkpad in (
            ("layout", False, False),
            ("with_pad", True, False),
            ("thinkpad", False, True),
        ):
            raw = touch_startup.scene(
                pad, preload=True, thinkpad=thinkpad, generation=self.generation
            )
            self.assertIn(f"GENERATION {self.generation}".encode(), raw)
            self.assertIn(b"N FOR A NOTE", raw)
            self.assertEqual(digest(raw), inputs[which])

    def test_rekey_before_and_after_publication(self):
        record = json.loads(self.archive.read_bytes())
        cases = set(itertools.product(("kvm", "tcg"), ("Predator", "ThinkPad")))
        pending = {(*case, phase) for case in cases for phase in ("WAITING", "SENT")}
        maps = {}
        for row in record["guests"]:
            model = row["profile"]
            pending.remove((row["accel"], model, row["rekey_phase"]))
            self.assertEqual(row["height"], 1080 if model == "Predator" else 1200)
            self.assertEqual(
                maps.setdefault(model, row["offline_map_sha256"]),
                row["offline_map_sha256"],
            )
            self.assertEqual(row["mouse_phase"], 3)
            self.assertEqual(row["phase"], "VERIFIED")
            self.assertEqual(row["puts"], [1])
            self.assertEqual(row["reads"], [1])
            self.assertEqual(row["draft_bytes"], len(notebook_boot.DRAFT))
            self.assertEqual(row["frozen_bytes"], len(notebook_boot.SAMPLE))
            self.assertEqual(row["offline_keys"], row["frozen_bytes"])
            self.assertEqual(
                row["revision_sha256"], digest(notebook_boot.SAMPLE.encode())
            )
            self.assertEqual(row["worker"], "B")
            self.assertGreater(row["partial_bytes_discarded"], 4000)
            self.assertEqual(row["retries"], 0)
            for flag in (
                "committed_map_restored",
                "stale_ticket_refused",
                "private_pad_round_trip",
                "map_shortcuts_typed",
            ):
                self.assertTrue(row[flag])
        self.assertFalse(pending)
        self.assertEqual(len(set(maps.values())), 2)
        for control in record["controls"]:
            cases.remove((control["accel"], control["profile"]))
            self.assertEqual(control["other_key_generation"], 1)
        self.assertFalse(cases)
