"""Check the EFI operator against the hosted workspace and adversarial replies."""

import shutil
import subprocess
import tempfile
import unittest
from itertools import product
from pathlib import Path

from harness.counts import encode
from harness.workspace import local_counts

ROOT = Path(__file__).resolve().parents[1]


def cases():
    yield b""
    for length in range(1, 11):
        for text in product(b"x\n", repeat=length):
            data = bytes(text)
            yield data[:-1]
            yield data
    for unit in (b" ", b"~", b"\n", b"ab\n\n", bytes(range(32, 127))):
        data = (unit * (4096 // len(unit) + 1))[:4096]
        yield data[:-1]
        yield data


class Local(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_untrusted_reply_and_all_short_line_boundaries(self):
        drafts = list(cases())
        stream = b"".join(len(d).to_bytes(2, "little") + d for d in drafts)
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "check"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O1",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-Iworlds/portable",
                    "-Ibench/keep_media/worker",
                    "tests/native/media_worker.c",
                    "worlds/portable/desktop.c",
                    "worlds/portable/keep.c",
                    "-o",
                    exe,
                ],
                check=True,
                cwd=ROOT,
            )
            lines = subprocess.check_output(
                [exe], input=stream, timeout=10
            ).splitlines()
        self.assertEqual(len(lines), len(drafts))
        previous = b""
        for data, line in zip(drafts, lines):
            report = b" / ".join(encode(local_counts(data)).splitlines())
            extended = bool(previous) and data.startswith(previous) and data != previous
            method = b"(extended)" if extended else b"(full)"
            self.assertEqual(
                line,
                b"F6  Count draft    " + report + b"    Checked locally " + method,
                data[:32],
            )
            self.assertLessEqual(len(line), 78)
            previous = data
