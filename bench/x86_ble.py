"""Run the direct BLE protocol against a USB controller model on x86 QEMU."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import select
import struct
import time
from hashlib import sha256
from pathlib import Path

from bench.ble_usb import boot
from harness import ble_art, x86_ble as ble
from harness.x86_boot import GLYPHS
from tools import build_x86, x86_ble_kit, x86_media

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "gate/x86/ble"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def panel(ppm, *, glyphs=GLYPHS, full=False):
    header = re.match(rb"P6\n(\d+) (\d+)\n255\n", ppm)
    w, h = map(int, header.groups())
    k = min(w // 544, h // 384)
    left, top = (w - 496 * k) // 2, (h - 352 * k) // 2
    if full:
        left = top = 0

    def pixel(x, y):
        at = header.end() + 3 * ((top + k * y) * w + left + k * x)
        return ppm[at : at + 3]

    def read(x, y, n):
        def digit(start):
            rows = tuple(
                sum(
                    (pixel(start + c * 2, y + r * 2) == b"\xef\xf7\xff") << (4 - c)
                    for c in range(5)
                )
                for r in range(7)
            )
            return glyphs.get(rows, "?")

        return "".join(digit(x + 12 * i) for i in range(n))

    return read, pixel


class Peer:
    def __init__(self, radio):
        self.radio = radio
        self.drop = False
        self.connections = 0
        self.writes = 0

    def connect(self):
        self.radio.connect()
        self.connections += 1
        check(self.radio.att(b"\x02\x05\x02") == b"\x03\x17\x00", "MTU")
        # Walk the actual primary services and the 128-bit characteristic.
        from uuid import UUID

        start = 1
        while start <= 9:
            group = self.radio.att(struct.pack("<BHHH", 16, start, 65535, 0x2800))
            check(group[0] == 17 and len(group) == group[1] + 2, "service list")
            end = int.from_bytes(group[4:6], "little")
            check(start <= end <= 9, "service range")
            start = end + 1
        check(group[6:] == UUID(ble.SERVICE).bytes[::-1], "service UUID")
        check(
            self.radio.att(bytes.fromhex("10 0a00 ffff 0028")) == bytes.fromhex("01 10 0a00 0a"),
            "end of discovery",
        )
        char = self.radio.att(bytes.fromhex("08 0700 0900 0328"))
        check(
            char == bytes.fromhex("09 15 0800 0e 0900") + UUID(ble.CHARACTERISTIC).bytes[::-1],
            "characteristic UUID",
        )

    async def reconnect(self):
        self.radio.disconnect()
        self.connect()

    async def transfer(self, packet):
        for part in ble.fragments(packet):
            check(self.radio.att(b"\x12\x09\0" + part) == b"\x13", "ATT write failed")
            self.writes += 1
        if self.drop:
            self.drop = False
            raise ConnectionError("Deliberate lost reply")
        return self.read()

    def read(self):
        data = bytearray()
        self.reads = 0
        while len(data) <= 176:
            self.reads += 1
            body = self.radio.att(struct.pack("<BHH", 12, 9, len(data)) if data else b"\x0a\x09\0")
            check(body and body[0] == (13 if data else 11), "ATT read failed")
            data.extend(body[1:])
            if len(body) < 23:
                return bytes(data)
        raise ValueError("Overlong GATT reply")


def check_hidden(shot):
    _, pixel = panel(shot)
    for x0, x1, y0, y1 in ((0, 384, 134, 148), (430, 496, 94, 160)):
        check(
            all(pixel(x, y) == b"\x07\x15\x21" for x in range(x0, x1) for y in range(y0, y1)),
            "Boot key or QR still visible",
        )


async def exercise(peer, key, capture, press):
    op = ble.Operator(peer, key)
    state = await op.request()
    check(state.next == 1 and state.state == "empty", "Expected a fresh machine")
    check_hidden(capture())
    forged = ble.encode(bytes(16), 1, ble.WRITE, 32, b"x")
    check(not await peer.transfer(forged), "Wrong key accepted")
    old = ble.encode(key, 1, ble.WRITE, 32, b"old")
    values = bytes([7, 13, 29, 42])
    await op.write(32, values)
    check(ble.decode(key, old, await peer.transfer(old)).rejected, "Stale command accepted")
    check(await op.read(32, 4) == values, "Input changed")
    # Lose a fragment mid-load and reconnect before committing any bytes.
    before = op.state.next
    candidate = ble.encode(key, before, ble.BEGIN, 0, bytes(128))
    parts = list(ble.fragments(candidate))
    check(peer.radio.att(b"\x12\x09\0" + parts[0]) == b"\x13", "First fragment")
    await peer.reconnect()
    check(peer.radio.att(b"\x12\x09\0" + parts[1])[0] == 1, "Continuation across connections")
    check((await op.request()).next == before and op.state.staged == 0, "Partial request committed")
    program = ble.assemble((EXAMPLES / "sum.seed").read_text()) + bytes(256)
    await op.install(program)
    check(op.state.size == len(program), "Incomplete load")
    # Bad branch and hash must both leave the old executable intact.
    bad = bytes.fromhex("09 00 ff ff")
    await op.request(ble.BEGIN, data=bad)
    for digest in (bytes(32), sha256(bad).digest()):
        try:
            await op.request(ble.INSTALL, data=digest)
        except ValueError as exc:
            check("rejected" in str(exc), "Unexpected error on invalid load")
        else:
            raise ValueError("Bad program accepted")
    before = op.state.next
    peer.drop = True
    result = await op.request(ble.RUN)
    check(
        result.next == before + 1 and result.state == "halted" and result.value == sum(values),
        "Lost reply caused incorrect execution",
    )
    check(await op.read(36, 1) == bytes([sum(values)]), "Sum not stored")
    await op.install(ble.assemble("again: addi r0 r0 1\njnz r0 again"))
    slices = [await op.request(ble.RUN) for _ in range(2)]
    check(
        [(s.state, s.value) for s in slices] == [("yielded", 32768), ("yielded", 65536)],
        "Runaway loop",
    )
    await op.install(ble.assemble("set r0 1"))
    check((await op.request(ble.RUN)).state == "fault", "Fallthrough fault")
    await op.install(ble.assemble((EXAMPLES / "bars.seed").read_text()))
    for _ in range(3):
        state = await op.request(ble.RUN)
    check(state.state == "halted", "Replacement did not complete")
    expected = bytes([sum(values), 175, 255])
    pixel = panel(capture())[1]
    check(
        all(pixel(x, 186 + y) == expected for x, y in ((0, 0), (128, 64), (255, 127))),
        "Display mismatch",
    )
    sample = bytes(range(128))
    await op.write(65408, sample)
    check(await op.read(65408, 128) == sample, "Full block roundtrip failed")
    await op.install(ble.assemble((EXAMPLES / "probe.seed").read_text()))
    hardware = await op.request(ble.RUN)
    check(hardware.value == 0x000D1B36, "Loaded probe did not report the QEMU xHCI identity")
    await op.install(ble.assemble((EXAMPLES / "type.seed").read_text()))
    check((await op.request(ble.RUN)).state == "waiting", "Did not wait for keyboard")
    for keys in (("shift", "a"), ("b",), ("backspace",), ("1",)):
        press(*keys)
    active = await op.request()
    check(active.state == "waiting" and active.value == 4, "Typing interrupted operator")
    check(panel(capture())[0](268, 186, 2) == "A1", "Program echo or erase failed")
    press("ret")
    finished = await op.request()
    check(finished.state == "halted" and finished.value == 5, "Enter did not end the program")
    press("f2")
    peer.radio.wait(lambda: peer.radio.advertising, 5)
    new = bytes.fromhex(panel(capture())[0](0, 134, 32))
    check(key != new, "Key was reused")
    peer.connect()
    check(not await peer.transfer(ble.encode(key, 1, ble.WRITE, 32, b"x")), "Old key accepted")
    replacement = ble.Operator(peer, new)
    fresh = await replacement.request()
    check_hidden(capture())
    check(
        fresh.next == 1
        and fresh.value == finished.value
        and await replacement.read(32, 4) == values,
        "Keyboard rekey lost installed state",
    )
    return {
        "connections": peer.connections,
        "att_writes": peer.writes,
        "retries": op.retries,
        "sum": result.value,
        "loop_values": [s.value for s in slices],
        "rgb": expected.hex(),
        "next": op.state.next,
        "full_block_bytes": len(sample),
        "bad_loads_rejected": 2,
        "checks": [
            "wrong key",
            "stale sequence",
            "interrupted fragment",
            "missing reply",
            "resume loop",
            "fallthrough fault",
            "replacement",
            "framebuffer",
            "last block",
            "PCI identity",
            "local typing with connected operator",
            "program echo and backspace",
            "local rekey",
        ],
    }


def readback(root, image):
    """Read just the kit files. Refuse to boot any changed inputs."""
    expected = x86_media._read_loader(image)
    with (root / x86_media.PATH).open("rb") as stream:
        app = stream.read(len(expected) + 1)
    check(app == expected, "Removable EFI differs from verified build")
    files = {}
    art = root / "EFI/POSITRON" / ble_art.NAME
    if art.exists():
        with art.open("rb") as stream:
            data = stream.read(65537)
        check(data == ble_art.encode(ble_art.theme()), "Unexpected startup drawing on removable volume")
        files[ble_art.NAME] = data
    for name, (_, digest) in x86_ble_kit.FILES.items():
        with (root / "EFI/POSITRON" / name).open("rb") as stream:
            data = stream.read(832 * 1024)
        check(sha256(data).hexdigest() == digest, f"Unexpected {name} on removable volume")
        files[name] = data
    return x86_media.build(app), files


def preview(accel, output):
    """Render synthetic text on a fresh model. Never save the key screen."""
    with boot(accel, files={ble_art.NAME: ble_art.encode(ble_art.theme())}) as (radio, capture, press):
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        op = ble.Operator(peer, key)
        asyncio.run(op.request())
        asyncio.run(op.install(ble.assemble((EXAMPLES / "type.seed").read_text())))
        asyncio.run(op.request(ble.RUN))
        for char in "Hello, Positron!":
            if char == "!":
                press("shift", "1")
            elif char.isupper():
                press("shift", char.lower())
            else:
                press({",": "comma", " ": "spc"}.get(char, char))
        shot = capture()
        _, pixel = panel(shot)
        bg, cyan, green = map(bytes.fromhex, ("071521", "61ddeb", "60e6ad"))
        check(
            pixel(128, 250) == pixel(133, 250) == bg and pixel(128, 255) == cyan
            and pixel(212, 207) == pixel(212, 212) == pixel(217, 207) == bg
            and pixel(216, 211) == green,
            "Expected a central minus and an orbiting plus",
        )
        check_hidden(shot)
        with output.open("xb") as stream:
            stream.write(shot)


def trial(accel, revision=None, volume=None):
    image = build_x86.verified_image(ble=True)
    if revision == "unsupported":
        check(volume is None, "Use a synthetic image for the unsupported radio")
        with boot(accel, image, revision) as (radio, capture, press):
            end = time.monotonic() + 40
            while time.monotonic() < end:
                if select.select([radio.sock], [], [], 0.1)[0]:
                    radio.handle()
                    continue
                if panel(capture())[0](402, 58, 8) == "00000223":
                    break
            else:
                raise TimeoutError("Did not reject the unsupported USB controller")
            press("shift", "a")
            press("1")
            read, _ = panel(capture())
            check(read(268, 186, 2) == "A1", "No typing after USB failure")
            caps = {name: read(x, 134, 8) for name, x in zip(("hcs1", "hcs2", "page"), (60, 228, 396))}
            check(int(caps["hcs1"], 16) >> 24 >= 14 and int(caps["page"], 16) & 1, "USB diagnostics")
            check(int(caps["hcs2"], 16) != 0xFFFFFFFF, "Invalid scratchpad report")
            check(not radio.commands, "Unknown controller received an HCI command")
            return {
                "accel": accel,
                "physical": False,
                "radio": "unsupported USB model",
                "efi_sha256": sha256(x86_media._read_loader(image)).hexdigest(),
                "error": "00000223",
                "capabilities": caps,
                "hci_commands": 0,
                "local_typing": True,
            }
    if volume is not None:
        check(revision is not None, "Select a revision for the readback run")
        image, files = readback(volume, image)
    else:
        files = x86_ble_kit.inputs(Path("/lib/firmware/intel")) if revision is not None else {}
    with boot(accel, image, revision, files) as (radio, capture, press):
        peer = Peer(radio)
        peer.connect()
        if files:
            check(radio.ddc == files[radio.firmware + ".DDC"], "Wrong controller configuration")
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        start = time.monotonic()
        result = asyncio.run(exercise(peer, key, capture, press))
        elapsed = round(time.monotonic() - start, 3)
        if volume is not None:
            result["readback"] = {name: sha256(data).hexdigest() for name, data in files.items()}
        return dict(
            accel=accel,
            radio="usb-redir model",
            physical=False,
            efi_sha256=sha256(x86_media._read_loader(image)).hexdigest(),
            revision=revision,
            firmware_fragments=radio.fragments,
            usb=radio.stats,
            hci_opcodes=[hex(n) for n in radio.commands],
            seconds=elapsed,
            **result,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument(
        "--revision",
        choices=("0", "16", "ax211", "ax211-rsa", "ax211-alt", "unsupported"),
        help="model an Intel cold boot or an unknown USB ID",
    )
    parser.add_argument(
        "--readback", type=Path, help="use the verified EFI and radio files on a mounted FAT volume"
    )
    parser.add_argument(
        "--preview", type=Path, help="save the authenticated typing demo as a new PPM"
    )
    args = parser.parse_args()
    if args.preview:
        if args.readback or args.revision:
            parser.error("Preview uses the default synthetic radio")
        preview(args.accel, args.preview)
        parser.exit()
    rev = int(args.revision) if args.revision in ("0", "16") else args.revision
    print(json.dumps(trial(args.accel, rev, args.readback), indent=2))
