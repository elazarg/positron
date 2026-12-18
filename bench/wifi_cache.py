"""Stage pinned 9560 firmware in Predator RAM. No NIC access, no activation."""

import asyncio
import ctypes
import json
import struct
import sys
import time
from hashlib import sha256
from pathlib import Path

from bench import wifi_board as board
from bench import wifi_probe
from bench.operator.progress import Progress
from bench.x86_ble import check
from tools import live_x86, x86_radio

HEADER_SHA = "91c7ebb39a3200ed1b70d8a30b71bf0d8105c4ed7c0a22f49dbe7ff82cbd5951"
CODE, CHUNK, SIZE = 1536, 32768, 1519568
PARTS = (SIZE + CHUNK - 1) // CHUNK
ALL = (1 << PARTS) - 1


def compress(data):
    encode = ctypes.CDLL("liblz4.so.1").LZ4_compress_HC
    encode.argtypes = [
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
    ]
    encode.restype = ctypes.c_int
    buf = ctypes.create_string_buffer(live_x86.BANK - CODE - 4)
    n = encode(data, buf, len(data), len(buf), 12)
    check(n > 0, "Compressed block exceeds trial capacity")
    return buf.raw[:n]


def templates(tmp, image, prior=None):
    """Return unsigned bodies. A pinned manifest can also travel in the EFI."""
    check(
        len(image) == SIZE and sha256(image).hexdigest() == wifi_probe.PREDATOR[1],
        "Unexpected firmware",
    )
    raw, meta = board.template(
        tmp, Path(__file__).with_suffix(".c"), 15, HEADER_SHA, prior=prior
    )
    header = live_x86.HEADER
    magic, generation, _, entry, _, _ = header.unpack_from(raw)
    code = raw[header.size :]
    check(entry == 0 and len(code) <= CODE, "Bad fixed trial layout")

    def package(part, payload):
        body = (
            code.ljust(CODE, b"\0") + struct.pack("<HH", part, len(payload)) + payload
        )
        check(len(body) <= live_x86.BANK, "Bad trial size")
        h = header.pack(magic, generation, len(body), entry, 0, sha256(body).digest())
        return h + body

    parts = [image[i : i + CHUNK] for i in range(0, SIZE, CHUNK)]
    digests = [sha256(p).digest() for p in parts]
    manifest = package(PARTS, b"".join(digests))

    # A complete or check-only cache needs no block compression or signatures.
    def block(i):
        return package(i, compress(parts[i]))

    return meta, manifest, digests, block


def releases(tmp, key, image, prior=None):
    meta, manifest, digests, block = templates(tmp, image, prior)
    return (
        meta,
        board.signed(key, manifest),
        digests,
        lambda i: board.signed(key, block(i)),
    )


async def transfer(
    tmp, op, key, platform, firmware=Path("/lib/firmware"), limit=PARTS, progress=False
):
    check(0 <= limit <= PARTS, "Bad transfer limit")
    image = x86_radio.checked_input(firmware, *wifi_probe.PREDATOR)
    prior = await board.ready(op)
    meta, manifest, digests, block = releases(tmp, key, image, prior)
    before = await board.state(op)
    baseline = op.retries
    start = time.monotonic()
    times = []

    async def send(release):
        data, t = await board.trial(op, release, prior)
        times.append(t)
        return data

    async def survey():
        digest, present = struct.unpack("<32sQ", await send(manifest))
        check(
            present <= ALL
            and (present == ALL) == (digest.hex() == wifi_probe.PREDATOR[1]),
            "Manifest and whole-image hashes disagree",
        )
        return present

    initial = expected = await survey()
    sent = []
    for i in range(PARTS):
        if len(sent) == limit:
            break
        if (initial >> i) & 1:
            continue
        check(await send(block(i)) == digests[i], "Bad part readback")
        sent.append(i)
        expected |= 1 << i
        if progress:
            print(
                f"Verified {expected.bit_count()}/{PARTS} blocks, retries {op.retries - baseline}",
                file=sys.stderr,
                flush=True,
            )
    final = await survey() if sent else initial
    check(final == expected, "Cache changed during transfer")
    check(await board.ready(op) == prior, "Revision changed")
    after = await board.state(op)
    return {
        "platform": platform,
        "build": meta,
        "bytes": SIZE,
        "sha256": wifi_probe.PREDATOR[1],
        "parts": PARTS,
        "initial_matches": initial.bit_count(),
        "sent": sent,
        "matches": final.bit_count(),
        "whole_verified": final == ALL,
        "signed_bytes": sum(t["bytes"] for t in times),
        "upload_bytes": sum(t["upload_bytes"] for t in times),
        "elapsed_s": round(time.monotonic() - start, 3),
        "longest_trial_s": max(t["trial_s"] for t in times),
        "restored": True,
        "view_selection_and_mouse_preserved": before == after,
        "retries": op.retries - baseline,
        "stream": getattr(op.transport, "stream", False),
        "nic_access": False,
    }


if __name__ == "__main__":
    p = board.parser(__doc__)
    p.add_argument(
        "--progress",
        action="store_true",
        help="update the Wi-Fi card before and after transfer",
    )
    p.add_argument("--firmware", type=Path, default=Path("/lib/firmware"))
    p.add_argument(
        "--limit", type=int, default=PARTS, help="Maximum new blocks. Zero checks only."
    )
    args = p.parse_args()

    async def exercise(tmp, op, key, platform):
        if not args.progress:
            return await transfer(
                tmp, op, key, platform, args.firmware, args.limit, True
            )
        card = Progress(op)
        await card.report(
            "Wi-Fi",
            "running",
            "Load firmware" if args.limit else "Check firmware",
            f"Check {PARTS} blocks in RAM",
            "Verify in RAM",
        )
        try:
            result = await transfer(
                tmp, op, key, platform, args.firmware, args.limit, True
            )
        except Exception:
            try:
                await card.report(
                    "Wi-Fi", "unknown", "Cache interrupted", "Offline", "Check firmware"
                )
            except (ValueError, OSError, EOFError) as error:
                print(f"Progress unavailable: {error}", file=sys.stderr)
            raise
        try:
            if result["whole_verified"]:
                await card.report(
                    "Wi-Fi",
                    "passed",
                    "Firmware cached",
                    f"{PARTS}/{PARTS} verified. Offline.",
                    "Test radio",
                )
            else:
                await card.report(
                    "Wi-Fi",
                    "paused",
                    "Partial cache",
                    f"{result['matches']}/{PARTS} blocks. Offline.",
                    "Resume transfer",
                )
        except (ValueError, OSError, EOFError) as error:
            print(f"Progress unavailable: {error}", file=sys.stderr)
        return result

    print(json.dumps(asyncio.run(board.run(args, exercise)), indent=2))
