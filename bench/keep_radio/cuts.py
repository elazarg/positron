"""Disconnect on either side of every application exchange for one note."""

import argparse
import asyncio
import ctypes
import json
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.input_lab.wire import FRAME, check
from bench.operator.note_folder import ObservedFolder
from bench.portable_keep.service import HEADER, MAX_TEXT
from tools import portable

from .protocol import COMMAND, PUSH, REVISION, Connection, Service

HERE = Path(__file__).parent


def compile_editor(work):
    lib = work / "mailbox.so"
    subprocess.run(
        [
            "cc",
            "-std=c11",
            "-O1",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-shared",
            "-fPIC",
            "-Wl,-Bsymbolic",  # keep.c owns accept, including in a process with sockets.
            "-I",
            portable.CORE,
            "-I",
            portable.ADAPTER,
            HERE / "fixture.c",
            HERE / "mailbox.c",
            portable.CORE / "keep.c",
            "-o",
            lib,
        ],
        check=True,
    )
    efi = ctypes.CDLL(str(lib))
    efi.start_editor.restype = None
    efi.connection.restype = None
    efi.packet.restype = None
    efi.packet.argtypes = [
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_char_p,
        ctypes.c_void_p,
    ]
    efi.press.argtypes = [ctypes.c_uint, ctypes.c_char_p, ctypes.c_uint]
    return efi


class Cut(Exception):
    pass


class Local:
    """Drop one whole application command or its reply. No HCI or auth here."""

    def __init__(self, efi, cut=None):
        self.efi, self.cut = efi, cut
        self.wire = []
        self.disclosures = 0
        self.sent = 0
        self.frame_sent = 0
        self.requeued = 0
        self.lost_pages = 0
        efi.start_editor()

    async def exchange(self, op, data, validate):
        check(op == REVISION, "Unexpected operation")
        turn, pos, block = COMMAND.unpack(data)
        kind = "poll" if not turn else "reply" if pos >= PUSH else "pull"
        self.wire.append([turn, kind, pos % PUSH if turn else 0])
        if self.cut == (len(self.wire), "before"):
            raise Cut
        out = ctypes.create_string_buffer(FRAME)
        self.efi.packet(turn, pos, block, out)
        page = validate(out.raw)
        if pos == PUSH and block[:1] == b"U" and page.state == "queued":
            self.requeued += 1
        if page.offset == 0 and page.data.startswith(b"W"):
            check(
                self.disclosures == self.requeued, "New frame without a negative check"
            )
            self.disclosures += 1
            self.frame_sent = 0
        if page.data and page.state == "sent":
            check(
                page.offset == self.frame_sent,
                "Repeated or skipped a page in one frame",
            )
            self.frame_sent += len(page.data)
            self.sent += len(page.data)
        if self.cut == (len(self.wire), "after"):
            if page.data and page.state == "sent":
                self.lost_pages += 1
            raise Cut
        return page


async def one(efi, text, cut=None, *later):
    pending = iter(later)
    monitor = Local(efi, cut)
    link = Connection(monitor)
    confirmed = False
    with TemporaryDirectory() as tmp, closing(ObservedFolder(Path(tmp))) as folder:
        service = Service(folder)
        for _ in range(12 + 6 * len(later)):
            try:
                row = await link.serve(service)
            except Cut:
                efi.connection(0)
                if later:
                    check(efi.press(14, b"", 0), "Worker replacement refused")
                efi.connection(1)
                monitor.cut = next(pending, None)
                continue
            if row.length:
                continue
            if row.state == "idle" and not confirmed:
                check(
                    efi.press(12, b"", 0) and efi.press(13, text, len(text)),
                    "Local confirmation",
                )
                confirmed = True
                continue
            break
        else:
            raise AssertionError("Unbounded recovery")
        saved = list(folder.path.iterdir())
        check(confirmed and monitor.cut is None, "Missing intervention")
        check(
            monitor.requeued == monitor.lost_pages
            and monitor.disclosures == 1 + monitor.requeued,
            "Dispatch or publication disagrees with delivered pages",
        )
        check(
            row.state == "verified"
            and monitor.frame_sent == len(text) + HEADER.size
            and folder.puts == [1]
            and 1 <= len(folder.reads) <= 1 + bool(cut) + len(later)
            and len(saved) == 1
            and saved[0].read_bytes() == text,
            "Wrong final outcome",
        )
        return {
            "cut": (cut, *later) if later else cut,
            "handed_to_link": monitor.disclosures,
            "confirmed_no_attempt": monitor.requeued,
            "write_frame_bytes": monitor.sent,
            "puts": len(folder.puts),
            "reads": len(folder.reads),
            "final": row.state,
        }, monitor.wire


async def sweep(efi, size=3):
    check(1 <= size <= MAX_TEXT, "Choose 1 to 4096 bytes")
    text = (b"sunrise" * (1 + size // 7))[:size]
    baseline, wire = await one(efi, text)
    trials = []
    for index in range(1, len(wire) + 1):
        for side in ("before", "after"):
            row, seen = await one(efi, text, (index, side))
            check(wire[:index] == seen[:index], "Run diverged before intervention")
            trials.append(row)
    return {"size": size, "baseline": baseline, "exchanges": wire, "cuts": trials}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=3)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(
            json.dumps(
                asyncio.run(sweep(compile_editor(Path(tmp)), args.size)), indent=2
            )
        )
