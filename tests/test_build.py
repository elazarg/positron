"""Tests for tools/build.py, the workload corpus, and the three M0 workloads.

The unit tests cover the parts of the build that decide *what* gets built and
where it goes — a wrong answer there produces an image that looks fine and loads
at the wrong address.  The integration test does the only thing that actually
settles the question: builds the workloads and boots them in QEMU, asserting on
the bytes that came out of the serial port.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from tools import build as buildtool  # noqa: E402

NO_QEMU = bool(os.environ.get("POSITRON_NO_QEMU"))
HAVE_CARGO = shutil.which("cargo") is not None
HAVE_QEMU = shutil.which("qemu-system-riscv64") is not None
M0_WORKLOADS = ("crash", "hello", "hostile-spin")
WORKLOADS = M0_WORKLOADS + ("ether-echo", "http", "shell", "stream-shell")
LOAD_ADDRS = {
    "crash": 0x8000_0000,
    "hello": 0x8000_0000,
    "hostile-spin": 0x8000_0000,
    "ether-echo": 0x8023_0000,
    "http": 0x8024_0000,
    "shell": 0x8025_0000,
    "stream-shell": 0x8027_0000,
}
ENTRY_SYMBOLS = {
    "crash": "_start",
    "hello": "_start",
    "hostile-spin": "_start",
    "ether-echo": "_ether_echo_start",
    "http": "_http_start",
    "shell": "_shell_start",
    "stream-shell": "_stream_shell_start",
}


def boot(elf: Path, seconds: float) -> tuple[str, bool]:
    """Boot an ELF on QEMU `virt` for `seconds`; return (serial text, still running).

    Serial goes to a file, never to a pipe: with `-nographic` on a pipe the
    output is lost, which is a lesson this project has already paid for.
    """
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "serial.log"
        proc = subprocess.Popen(
            [
                "qemu-system-riscv64",
                "-M", "virt",
                "-m", "1024",
                "-smp", "4",
                "-display", "none",
                "-serial", f"file:{log}",
                "-bios", "none",
                "-kernel", str(elf),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            time.sleep(seconds)
            alive = proc.poll() is None
        finally:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:  # pragma: no cover - hung qemu
                proc.kill()
                proc.wait(5)
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    return text, alive


class DiscoveryTests(unittest.TestCase):
    def _packages(self, *kinds):
        packages = [pkg for pkg in buildtool.discover() if pkg.kind in kinds]
        self.assertEqual({pkg.kind for pkg in packages}, set(kinds))
        manifests = {p.parent for kind in kinds for p in (REPO / kind).glob("*/Cargo.toml")}
        self.assertCountEqual([pkg.src for pkg in packages], manifests)
        return packages

    def test_finds_every_workload(self) -> None:
        found = {pkg.name: pkg for pkg in buildtool.discover()}
        for name in WORKLOADS:
            self.assertIn(name, found)
            pkg = found[name]
            self.assertEqual(pkg.kind, "workloads")
            self.assertEqual(pkg.src, REPO / "workloads" / name)
            self.assertEqual(pkg.sidecar, REPO / "workloads" / name / f"{name}.json")
            self.assertEqual(pkg.outdir, REPO / "build" / "workloads")
        self.assertEqual(found["constructor0"].priv, "S")

    def test_manifest_names_match_directories(self) -> None:
        for pkg in self._packages("workloads"):
            name = pkg.name
            pkg_name, bin_name = buildtool.read_manifest(
                REPO / "workloads" / name / "Cargo.toml"
            )
            self.assertEqual(pkg_name, name)
            self.assertEqual(bin_name, name)

    def test_every_workload_has_the_full_kit(self) -> None:
        for pkg in self._packages("workloads"):
            name = pkg.name
            root = REPO / "workloads" / name
            for member in ("Cargo.toml", ".cargo/config.toml", "link.ld",
                           "src/main.rs", "README.md"):
                self.assertTrue((root / member).is_file(), f"{name}/{member} missing")

    def test_cargo_packages_select_the_installed_riscv_target(self) -> None:
        for pkg in self._packages("workloads", "recipes"):
            config = (pkg.src / ".cargo" / "config.toml").read_text(
                encoding="utf-8"
            )
            self.assertIn(
                'target = "riscv64imac-unknown-none-elf"',
                config,
                f"{pkg.name} cannot be built directly from its crate directory",
            )
            self.assertNotIn(
                "unknown-none-elf.json",
                config,
                f"{pkg.name} names a repository target file that does not exist",
            )


class EnvironmentTests(unittest.TestCase):
    def test_cargo_target_dir_is_forced_into_the_repo(self) -> None:
        env = buildtool.cargo_env()
        self.assertEqual(env["CARGO_TARGET_DIR"], str(REPO / "build" / "cargo"))

    def test_rustflags_is_dropped(self) -> None:
        # RUSTFLAGS in the environment makes cargo ignore .cargo/config.toml's
        # rustflags, which is where -Tlink.ld lives.
        os.environ["RUSTFLAGS"] = "-C debuginfo=2"
        try:
            self.assertNotIn("RUSTFLAGS", buildtool.cargo_env())
        finally:
            os.environ.pop("RUSTFLAGS", None)

    def test_physical_gate_has_isolated_artifact_and_cargo_paths(self) -> None:
        gate = next(pkg for pkg in buildtool.discover() if pkg.kind == "gate")
        selected = buildtool.select_gate_platform([gate], "beaglev-fire")[0]
        self.assertEqual(selected.name, "gate-beaglev-fire")
        self.assertEqual(selected.bin_name, "gate")
        self.assertEqual(selected.features, ("beaglev-fire",))
        self.assertEqual(
            selected.target_dir,
            REPO / "build" / "cargo-beaglev-fire",
        )
        self.assertEqual(
            selected.sidecar,
            REPO / "gate" / "gate-beaglev-fire.json",
        )
        self.assertEqual(
            buildtool.cargo_env(selected.target_dir)["CARGO_TARGET_DIR"],
            str(REPO / "build" / "cargo-beaglev-fire"),
        )

    def test_default_gate_keeps_the_workshop_paths(self) -> None:
        packages = buildtool.discover()
        self.assertEqual(
            buildtool.select_gate_platform(packages, "qemu-virt"),
            packages,
        )

    def test_unknown_gate_platform_is_refused(self) -> None:
        with self.assertRaises(buildtool.BuildError):
            buildtool.select_gate_platform([], "imaginary")

    def test_beaglev_hss_handoff_is_four_hart_m_mode_without_opensbi(self) -> None:
        config = (
            REPO / "gate" / "targets" / "beaglev-fire-hss.yaml"
        ).read_text(encoding="utf-8")
        entry_points = config.split("hart-entry-points:", 1)[1].split(
            "payloads:", 1
        )[0]
        for hart in range(1, 5):
            self.assertIn(f"u54_{hart}: '0x80000000'", entry_points)
        self.assertIn("owner-hart: u54_1", config)
        for hart in range(2, 5):
            self.assertIn(f"secondary-hart: u54_{hart}", config)
        self.assertIn("priv-mode: prv_m", config)
        self.assertIn("skip-opensbi: true", config)


class TableTests(unittest.TestCase):
    def test_table_reports_sidecar_facts(self) -> None:
        pkg = buildtool.Package("hello", "hello", "workloads", REPO / "workloads" / "hello")
        res = buildtool.Result(
            package=pkg,
            sidecar={
                "load_addr": 0x8000_0000,
                "entry": 0x8000_0000,
                "size": 140,
                "sha256": "sha256:" + "ab" * 32,
            },
            ok=True,
        )
        table = buildtool.format_table([res])
        self.assertIn("0x80000000", table)
        self.assertIn("140", table)
        self.assertIn("sha256:" + "ab" * 32, table)

    def test_table_marks_a_package_with_no_sidecar(self) -> None:
        pkg = buildtool.Package("gate", "gate", "gate", REPO / "gate")
        table = buildtool.format_table([buildtool.Result(package=pkg)])
        self.assertIn("gate", table)
        self.assertIn("?", table)


class OutputsAreReplacedWholeTests(unittest.TestCase):
    """Even outside the suite, a reader can boot a previous build during a rebuild."""

    def check(self, write) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "gate.elf"
            target.write_bytes(b"old image, complete")
            with target.open("rb") as reader:      # a machine being launched
                write(target, b"new image, complete and longer")
                self.assertEqual(reader.read(), b"old image, complete")
            self.assertEqual(target.read_bytes(), b"new image, complete and longer")
            self.assertEqual(os.listdir(tmp), ["gate.elf"])

    def test_an_installed_elf_never_shows_a_reader_a_partial_copy(self) -> None:
        def write(target: Path, data: bytes) -> None:
            built = target.with_name("built")
            built.write_bytes(data)
            buildtool.install(built, target)
            built.unlink()

        self.check(write)

    def test_a_flattened_blob_never_shows_a_reader_a_partial_copy(self) -> None:
        from tools import blobpack

        self.check(lambda target, data: blobpack._write(str(target), data))

    def test_a_failed_copy_leaves_the_old_image_and_no_partial_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "gate.elf"
            target.write_bytes(b"old image")
            with self.assertRaises(OSError):
                buildtool.install(Path(tmp) / "absent", target)
            self.assertEqual(target.read_bytes(), b"old image")
            self.assertEqual(os.listdir(tmp), ["gate.elf"])


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
@unittest.skipUnless(HAVE_CARGO, "cargo is not installed")
@unittest.skipUnless(HAVE_QEMU, "qemu-system-riscv64 is not installed")
class BuildAndBootTests(unittest.TestCase):
    """The whole point: the images build, and the machine does what they say."""

    @classmethod
    def rebuild(cls):
        return subprocess.run(
            [sys.executable, str(cls.repo / "tools" / "build.py")],
            cwd=cls.repo,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )

    @classmethod
    def setUpClass(cls) -> None:
        # Build the checkout's actual inputs (including local source changes)
        # but never replace a guest or sidecar another test is about to read.
        tmp = tempfile.TemporaryDirectory(prefix="positron-build-")
        cls.addClassCleanup(tmp.cleanup)
        cls.repo = Path(tmp.name)
        for name in (*buildtool.SOURCE_ROOTS, buildtool.GATE_ROOT, "harness", ".cargo"):
            shutil.copytree(
                REPO / name, cls.repo / name,
                ignore=shutil.ignore_patterns("target", "__pycache__"),
            )
        (cls.repo / "tools").mkdir()
        for name in ("rust-toolchain.toml", "tools/build.py", "tools/blobpack.py"):
            shutil.copyfile(REPO / name, cls.repo / name)
        proc = cls.rebuild()
        if proc.returncode != 0:
            # Deliberately NOT a SkipTest.  This class is the only place anything
            # boots a built ELF and asserts on real serial bytes, and turning a red
            # build into a skip meant the suite reported "OK (skipped=1)" while
            # thirteen tests silently did not run — and every exit report that
            # quoted "the suite is green" inherited that.  A broken build is a test
            # failure, loudly.
            raise AssertionError(
                f"tools/build.py exited {proc.returncode}; the boot tests cannot "
                f"run and must not be skipped:\n{proc.stdout}\n{proc.stderr}"
            )
        cls.table = proc.stdout
        cls.out = cls.repo / "build" / "workloads"

    def test_artifacts_and_sidecars_exist(self) -> None:
        for name in WORKLOADS:
            self.assertTrue((self.out / f"{name}.elf").is_file())
            self.assertTrue((self.out / f"{name}.bin").is_file())
            path = Path("workloads") / name / f"{name}.json"
            self.assertEqual((self.repo / path).read_bytes(), (REPO / path).read_bytes())
            sidecar = json.loads((self.repo / path).read_bytes())
            self.assertEqual(sidecar["name"], name)
            self.assertEqual(sidecar["load_addr"], LOAD_ADDRS[name])
            self.assertEqual(sidecar["entry"], LOAD_ADDRS[name])
            self.assertEqual(sidecar["size"], (self.out / f"{name}.bin").stat().st_size)
            self.assertIn(ENTRY_SYMBOLS[name], sidecar["symbols"])

    def test_blobpack_and_objcopy_agree(self) -> None:
        for name in WORKLOADS:
            cross = self.out / f"{name}.objcopy.bin"
            if not cross.is_file():
                self.skipTest("no objcopy available for the cross-check")
            packed = (self.out / f"{name}.bin").read_bytes()
            objcopied = cross.read_bytes()
            self.assertEqual(
                packed[:len(objcopied)],
                objcopied,
                f"{name}: loaded prefix differs between blobpack and objcopy",
            )
            self.assertEqual(
                packed[len(objcopied):],
                bytes(len(packed) - len(objcopied)),
                f"{name}: blobpack's .bss tail is not zero",
            )

    def test_build_is_idempotent(self) -> None:
        before = {
            name: (self.repo / "workloads" / name / f"{name}.json").read_bytes()
            for name in WORKLOADS
        }
        proc = self.rebuild()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for name in WORKLOADS:
            self.assertEqual(
                before[name],
                (self.repo / "workloads" / name / f"{name}.json").read_bytes(),
                f"{name}: sidecar changed on a rebuild",
            )

    def test_hello_prints_its_line_and_stays(self) -> None:
        text, alive = boot(self.out / "hello.elf", 2.0)
        self.assertEqual(text, "hello from positron workload\n")
        self.assertTrue(alive, "hello exited; it must park")

    def test_crash_prints_then_traps(self) -> None:
        text, alive = boot(self.out / "crash.elf", 2.0)
        self.assertEqual(text, "crash workload starting\n")
        self.assertTrue(alive, "crash exited; it must trap and spin")

    def test_hostile_spin_is_silent_and_endless(self) -> None:
        text, alive = boot(self.out / "hostile-spin.elf", 2.0)
        self.assertEqual(text, "", "hostile-spin must print nothing")
        self.assertTrue(alive, "hostile-spin exited; it must never yield")


if __name__ == "__main__":
    unittest.main()
