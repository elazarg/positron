"""Boot, disk ownership and game imports. Never download files from the test suite."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from harness.dashboard.data import description
from harness.worlds.dos.library import add, initialize, prepare, queue
from harness.worlds.dos.machine import ROOT, GATE, IMAGE, BLOCK, PROTECT, machine
from harness.worlds.dos.media import CACHE, OFFSET, SECTORS, fat, mtools
from harness.worlds.dos.mount import Image


def available(*names):
    return all(shutil.which(name) for name in names)


MEDIA = (all((CACHE / f).is_file() for f in ("msdos400.ima", "ctmouse.zip", "himemx.zip"))
         and available("nasm") and (available("mcopy") or (CACHE / "mtools.deb").is_file()))
QEMU = (not os.environ.get("POSITRON_NO_QEMU") and GATE.exists() and IMAGE.exists()
        and available("qemu-system-riscv64"))


@contextmanager
def scratch():
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
        yield Path(tmp)


class Imports(unittest.TestCase):
    def test_zip_keeps_paths_and_imports_are_distinct(self):
        with scratch() as root:
            target = root / "drive"
            initialize(target)
            path = root / "My old game.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("BIG\\GAME.EXE", b"version one")
                z.writestr("BIG/DATA/FILE.1", b"data")
            queue(target, [path, path])
            for name in ("MYOLDGAM", "MYOLDGA2"):
                folder = target / "INBOX" / name / "BIG"
                self.assertEqual((folder / "GAME.EXE").read_bytes(), b"version one")
                self.assertEqual((folder / "DATA/FILE.1").read_bytes(), b"data")
            self.assertTrue(path.exists())

    def test_bad_members_leave_no_partial_game(self):
        with scratch() as root:
            archive = root / "pack.zip"
            dest = root / "inbox"
            dest.mkdir()
            for name in ("../escape", "/BAD", "C:/BAD", "a/..\\b", "aux.txt", "file.com", "a//b"):
                with self.subTest(name=name), zipfile.ZipFile(archive, "w") as z:
                    z.writestr("FILE.COM", b"ok")
                    z.writestr(name, b"bad")
                with self.assertRaises(ValueError):
                    add(dest, archive)
                self.assertEqual(list(dest.iterdir()), [])

    def test_drive_rejects_recursive_imports_and_links(self):
        with scratch() as root:
            initialize(root)
            with self.assertRaises(ValueError):
                add(root / "INBOX", root)
            game = root / "foo"
            game.mkdir()
            (game / "link").symlink_to(root / "IMPORTED")
            with self.assertRaises(ValueError):
                add(root / "INBOX", game)

    def test_bridge_only_exposes_image_and_bounds_writes(self):
        with scratch() as root:
            path = root / "C.IMG"
            path.write_bytes(bytes(512))
            bridge = Image(path, None)
            try:
                self.assertEqual(struct.unpack_from("<Q", bridge.dispatch(1, 1, b"C.IMG\0"))[0], 2)
                with self.assertRaises(FileNotFoundError):
                    bridge.dispatch(1, 1, b"../other\0")
                with self.assertRaises(OSError) as raised:
                    bridge.dispatch(16, 2, struct.pack("<QQI", 2, 511, 2))
                self.assertEqual(raised.exception.errno, errno.ENOSPC)
            finally:
                bridge.close()

    @unittest.skipUnless(MEDIA, "launch the DOS world once to cache the media")
    def test_fat16_loader_aliases_and_import_rollback(self):
        with scratch() as root:
            mtools()
            initialize(root)
            with zipfile.ZipFile(root / "INBOX/Race.zip", "w") as z:
                z.writestr("Long Folder/Setup FILE.EXE", b"test")
                z.writestr("SAVE.DAT", b"original")
            self.assertEqual(prepare(root), 2)
            image = root / "C.IMG"
            self.assertEqual(image.stat().st_size, SECTORS * 512)
            with image.open("rb") as f:
                f.seek(OFFSET)
                boot = f.read(512)
                self.assertEqual(boot[36], 128)
                self.assertEqual(boot[510:], b"\x55\xaa")
                self.assertEqual(struct.unpack_from("<I", boot, 28)[0], 63)
            bat = fat(image, "mtype", "::/PTOOLS/PLAY.BAT")
            self.assertIn(b"cd \\GAMES\\RACE\\LONGFO~1\r\nSETUPF~1.EXE", bat)
            (root / "INBOX/Race.zip").write_bytes(b"broken")
            before = image.stat()
            with self.assertRaises(zipfile.BadZipFile):
                prepare(root)
            self.assertEqual(image.stat(), before)
            self.assertEqual(fat(image, "mtype", "::/GAMES/RACE/SAVE.DAT"), b"original")
            self.assertTrue((root / "INBOX/Race.zip").exists())


@unittest.skipUnless(QEMU, "needs QEMU and the built gate and drive")
class DriveTests(unittest.TestCase):
    def test_hart_handles_cache_invalidation_and_read_only(self):
        with scratch() as root, machine(root, protected=True) as disk, tempfile.TemporaryFile() as f:
            f.write(b"x" * (BLOCK * 3))
            f.flush()
            fd = f.fileno()
            for _ in range(2):
                self.assertEqual(disk.read(2, fd, BLOCK-1, 2), b"xx")
            self.assertEqual(disk.sample()["hits"], 2)
            with self.assertRaises(OSError) as raised:
                disk.write(2, fd, BLOCK-1, b"YZ")
            self.assertEqual(raised.exception.errno, errno.EROFS)
            self.assertEqual(os.pread(fd, 2, BLOCK-1), b"xx")
            disk.request(PROTECT, start=0)
            self.assertEqual(disk.write(2, fd, BLOCK-1, b"YZ"), 2)
            self.assertEqual(disk.read(2, fd, BLOCK-1, 2), b"YZ")
            stats = disk.sample()
            self.assertEqual((stats["denied"], stats["written"], stats["misses"]), (1, 2, 4))

    @unittest.skipUnless(MEDIA and available("xvfb-run", "xauth", "dosbox-x", "fusermount3", "timeout")
                         and os.access("/dev/fuse", os.R_OK | os.W_OK), "needs DOS media, Xvfb and FUSE")
    def test_boot_microsoft_dos_restart_and_run_import(self):
        with scratch() as root:
            mtools()
            drive, run = root / "drive", root / "log"
            initialize(drive)
            (drive / "INBOX/CHECK.BAT").write_bytes(b"@VER > RESULT.TXT\r\n@PCINFO > PC.TXT\r\n")
            prepare(drive)
            # Use a private disk and a private X display. LOAD once, then run an
            # imported program with the same DOS command processor the player gets.
            startup = root / "AUTOEXEC.BAT"
            image = drive / "C.IMG"
            startup.write_bytes(fat(image, "mtype", "::/AUTOEXEC.BAT") +
                                b"IF EXIST ONCE.TXT GOTO READY\r\nECHO OK > ONCE.TXT\r\nLOAD\r\n"
                                b":READY\r\nCD \\GAMES\\CHECK\r\nCALL CHECK.BAT\r\nOFF\r\n")
            fat(image, "mcopy", "-o", startup, "::/")
            subprocess.run(["xvfb-run", "-a", "timeout", "-k", "5", "25", sys.executable,
                            "-m", "harness.worlds.dos", "--drive", drive, "--workdir", run],
                           cwd=ROOT, check=True, timeout=40,
                           env={**os.environ, "SDL_VIDEODRIVER": "x11", "SDL_AUDIODRIVER": "dummy"})
            self.assertIn(b"MS-DOS Version 4.00", fat(image, "mtype", "::/GAMES/CHECK/RESULT.TXT"))
            info = fat(image, "mtype", "::/GAMES/CHECK/PC.TXT")
            self.assertIn(b"Mouse driver installed", info)
            self.assertRegex(info, rb"XMS +[1-9][0-9]{4} KiB free")
            log = run / "transcript.jsonl"
            self.assertEqual(description("run/example", log)["kind"], "dos")
            states = [json.loads(row)["args"] for row in log.read_text().splitlines()]
            final = next(a["state"] for a in states if a.get("text") == "PC stopped")
            self.assertGreaterEqual(final["opens"], 2)
            self.assertGreater(final["hits"], 0)
            self.assertEqual(final["granted"], final["written"])
            self.assertGreater(final["written"], 1024)
