"""Run the production boot selector with in-memory UEFI file services."""

import platform
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_x86_media import loader
from tools import build_x86, live_x86
from tools.boot_cycle import build


def fixtures(work):
    key = work / "guest.pem"
    live_x86.generate(key)
    public = live_x86.public(key)
    marker = build.marker(public, bytes(range(32)))
    a = loader()
    b = a[:-1] + b"B"
    with (work / "fixtures.h").open("w") as out:

        def pin(declaration, data):
            out.write(declaration + "={" + ",".join(map(str, data)) + "};\n")

        pin("u8 modulus[257]", public)
        pin("const u8 marker_hash[]", build.digest(marker))
        pin("const u8 rescue_hash[]", build.digest(a))
        pin("static const u8 label[]", marker)
        pin("static const u8 image_a[]", a)
        pin("static const u8 image_b[]", b)
        for name, image, sequence, slot, role in (
            ("keep_a", a, 1, 0, build.KEEP),
            ("keep_b", b, 2, 1, build.KEEP),
            ("tie_a", a, 2, 0, build.KEEP),
            ("trial_a", a, 3, 0, build.TRIAL),
            ("trial_b", b, 2, 1, build.TRIAL),
        ):
            record = build.record(key, image, sequence, slot, role)
            pin(f"static const u8 {name}[512]", record)


@unittest.skipUnless(
    platform.machine().lower() in ("amd64", "x86_64")
    and shutil.which("cc")
    and shutil.which("openssl"),
    "x86-64 host compiler and OpenSSL",
)
class BootManager(unittest.TestCase):
    def test_signed_slot_selection_and_consumption(self):
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            fixtures(work)
            (work / "sha.c").write_text(build.shared_sha())
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    work,
                    "-I",
                    build.ROOT,
                    "-I",
                    build_x86.SOURCE,
                    "-I",
                    build_x86.SOURCE / "ble",
                    Path(__file__).resolve().with_name("native") / "boot_manager.c",
                    "sha.c",
                    "-o",
                    "test",
                ],
                check=True,
                cwd=work,
            )
            subprocess.run(["./test"], cwd=work, check=True, timeout=10)
