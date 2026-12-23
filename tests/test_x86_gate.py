"""Check both x64 acceptance paths and their separation from RV64 builds."""
import json
import os
import platform
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bench.hid import acpi, pad, route
from harness import x86_boot
from tests.test_x86_media import loader
from tools import (
    build_x86,
    kloc,
    portable,
    touch_boot,
    touch_desktop,
    touch_observer,
    touch_startup,
    x86_media,
)


class GateTests(unittest.TestCase):
    def test_standalone_llvm_needs_no_rustc(self):
        programs = {"lld-link-21": "/tools/lld-link-21"}
        with patch.dict(os.environ, {"LLD_LINK": ""}), \
                patch.object(shutil, "which", side_effect=programs.get), \
                patch.object(subprocess, "check_output") as rust:
            self.assertEqual(build_x86.linker(), ["/tools/lld-link-21"])
            programs["lld-link"] = "/tools/lld-link"
            self.assertEqual(build_x86.linker(), ["/tools/lld-link"])
            os.environ["LLD_LINK"] = "/selected"
            self.assertEqual(build_x86.linker(), ["/selected"])
            rust.assert_not_called()

    def test_port_budget_includes_loader_display_and_machine_code(self):
        counts = kloc.count_tree(str(build_x86.SOURCE))
        relative = {Path(f).relative_to("gate/x86").as_posix(): n for f, n in counts.items()}
        images = [build_x86.sources(display=True), build_x86.sources(), build_x86.sources(link=True), build_x86.sources(ble=True),
                  build_x86.sources(touch=True)]
        observer = set(touch_observer.observer_sources()) | set(touch_desktop.EXTRA)
        boot = {
            "touch/boot/" + name
            for name in (*touch_boot.STUBS, "console.S", "handoff.h", "portable.S",
                         "local.h", "portable.h")
        }
        workspace = {
            name.removeprefix("gate/x86/")
            for name in portable.inputs() if name.startswith("gate/x86/")
        }
        workspace.add("touch/boot/profiles.c")
        fixtures = [route.sources()]
        fixtures.extend(acpi.sources(key) for key in acpi.MODELS)
        for name in pad.PROFILES:
            fixtures.extend((pad.sources(name), route.sources(name)))
        for fixture in fixtures:
            self.assertLessEqual(pad.size(fixture), kloc.BUDGETS["stage1"])
            workspace.update(k.removeprefix("gate/x86/") for k in fixture if k.startswith("gate/x86/"))
        self.assertLessEqual(portable.line_count(), kloc.BUDGETS["stage1"])
        self.assertEqual(
            set(relative), set().union(*images, observer, touch_startup.STARTUP, boot, workspace)
        )
        self.assertLessEqual(portable.line_count(laptops=True), kloc.BUDGETS["stage1"])
        self.assertLessEqual(sum(relative[f] for f in set(images[-1]) | observer), kloc.BUDGETS["stage2"])
        for image in images[:-1]:
            self.assertLessEqual(sum(relative[f] for f in image), kloc.BUDGETS["stage1"])
        self.assertTrue(set(kloc.TRANSITION).issubset(images[-1]))
        for image in images:
            base = sum(relative[f] for f in image if f not in kloc.TRANSITION)
            self.assertLessEqual(base, kloc.BUDGETS["stage1"])
            self.assertLessEqual(sum(relative[f] for f in image), kloc.BUDGETS["stage2"])
        self.assertTrue(all(counts.values()))
        rv = kloc.count_tree(str(build_x86.SOURCE.parent))
        self.assertFalse(set(counts).intersection(rv))

    @unittest.skipUnless(platform.machine().lower() in ("amd64", "x86_64") and
                         shutil.which(build_x86.compiler()), "requires x86-64 Clang")
    def test_display_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "displays.exe"
            source = build_x86.ROOT / "tests/native/displays.c"
            subprocess.run([build_x86.compiler(), "-Wall", "-Werror", str(source),
                            "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_standalone_vm_has_no_witness_devices(self):
        for mode in ("kvm", "tcg"):
            args = x86_boot._argv(mode, standalone=True)
            self.assertIn("-nodefaults", args)
            self.assertNotIn("-chardev", args)
            self.assertIn("hypervisor=off", args[args.index("-cpu")+1])
            self.assertFalse(any("debugcon" in a or "serial" in a for a in args))

    def test_stale_sources_and_replaced_removable_loader_fail_readback(self):
        with tempfile.TemporaryDirectory() as path, patch.object(build_x86, "OUTPUT", Path(path)):
            out = Path(path)
            app = out / x86_media.PATH
            app.parent.mkdir(parents=True)
            app.write_bytes(loader())
            image = x86_media.build(loader())
            (out / "positron.img").write_bytes(image)
            record = {"sources": build_x86.sources(), "media": x86_media.verify(image)}
            manifest = out / "manifest.json"
            manifest.write_text(json.dumps(record))
            self.assertEqual(build_x86.verified_image(), image)
            app.write_bytes(loader()[:-1])
            with self.assertRaisesRegex(ValueError, "disagree"):
                build_x86.verified_image()
            record["sources"].pop("traps.S")
            manifest.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, "sources changed"):
                build_x86.verified_image()


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(shutil.which("qemu-system-x86_64") and
                     (x86_boot.OVMF / "OVMF_CODE_4M.fd").is_file() and
                     (x86_boot.OVMF / "OVMF_VARS_4M.fd").is_file() and
                     (build_x86.OUTPUT / "manifest.json").is_file(), "build x86-uefi and install OVMF")
class BootTests(unittest.TestCase):
    def test_same_image_with_and_without_controller(self):
        image = build_x86.verified_image()
        with_port = x86_boot.run(image)
        self.assertEqual(with_port["screen"]["displayed"], with_port["challenge"])
        self.assertEqual(with_port["lines"][-1], "HALT PASS")
        alone = x86_boot.run(image, standalone=True)
        self.assertEqual(alone["screen"]["displayed"], f"{43:016x}")
        self.assertIsNone(alone["challenge"])
        self.assertEqual(alone["image_sha256"], with_port["image_sha256"])
