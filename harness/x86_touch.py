"""Operate the touch instrument through an existing verified BLE session."""

import argparse
import asyncio
import json
import struct
from hashlib import sha256
from pathlib import Path

from harness import x86_ble as ble
from tools import build_x86, live_x86

CONTROLS = ("stop", "ps2", "probe", "wake", "reset", "reports", "stream")
FIELDS = [
    "mode",
    "error",
    "bytes",
    "packets",
    "x",
    "y",
    "buttons",
    "polls",
    "bus",
    "device",
    "status",
    "resets",
    "ready",
    "last_size",
]


def unpack(data):
    ids = struct.unpack_from("<4I", data)
    flags, tables = struct.unpack_from("<II", data, 16)
    names = [data[i : i + 8].decode("ascii") for i in range(24, 72, 8) if data[i]]
    return dict(
        controllers=[f"{i & 65535:04X}:{i >> 16:04X}" for i in ids],
        tpd0=bool(flags & 1),
        tables=tables,
        names=names,
        **dict(zip(FIELDS, struct.unpack("<14I", data[72:]), strict=True)),
    )


async def identify(operator):
    if (await operator.request()).data not in ble.PAD_VERSIONS:
        raise ValueError("Expected the dedicated touch image")
    return await receiver_report(operator)


async def receiver_report(operator):
    """Service receivers repeat the protocol and build ID together on page 1."""
    data = (await operator.request(offset=1)).data
    if len(data) != 128 or data[:4] not in ble.PAD_VERSIONS:
        raise ValueError("Expected a complete touch diagnostics page")
    return data[4:20].decode("ascii")


async def sample(operator):
    return unpack((await operator.request(offset=2)).data)


async def operate(operator, action, values):
    if action == "input":
        return {"input": (await operator.request(offset=4)).data.hex()}
    if action == "descriptor":
        return {"descriptor": (await operator.request(offset=3)).data.hex()}
    if action != "status":
        await operator.request(12, CONTROLS.index(action), bytes(values))
    if action == "ps2":
        await asyncio.sleep(0.4)
    result = await sample(operator)
    if action == "reports" and not result["error"]:
        descriptor = (await operator.request(offset=3)).data
        length = int.from_bytes(descriptor[4:6], "little")
        chunks = [
            (await operator.request(offset=5 + i)).data
            for i in range((length + 127) // 128)
        ]
        result["reports"] = b"".join(chunks).hex()
    return result


def key_path():
    return ble.audio_path().with_name("release.pem")


def release(key):
    """Sign only the verified build in this checkout."""
    build_x86.verified_image(touch=True)
    path = build_x86.OUTPUT / "touch"
    record = json.loads((path / "manifest.json").read_text())
    code = (path / "positron.live").read_bytes()
    header, body = code[: live_x86.HEADER.size], code[live_x86.HEADER.size :]
    magic, generation, size, entry, reserved, digest = live_x86.HEADER.unpack(header)
    if (
        magic != b"POSLIVE1"
        or not 0 <= entry < size == len(body) <= live_x86.BANK
        or generation != record["generation"]
        or reserved
        or sha256(body).digest() != digest
        or sha256(code).hexdigest() != record["runtime_sha256"]
    ):
        raise ValueError("Invalid release build")
    return header + live_x86.sign(key, header) + body


def same_report_owner(meta, reply, current):
    """A passive PAD2 reading still names this program and the same dispatch."""
    return (current.data == meta and current.next == reply.next
            and current.receipt == reply.receipt)


async def active_revision(op):
    """Check both the receiver's release record and the active program."""
    meta = (await op.request(offset=13)).data
    version, trial, staged, enabled, digest = struct.unpack("<4I32s", meta)
    report = await op.request(offset=14)
    (actual,) = struct.unpack("<I", report.data)
    if actual != version:
        raise ValueError("Runtime version differs from the resident record")
    if getattr(report, "retried_report", False):
        current = await op.request(offset=13)
        if not same_report_owner(meta, report, current):
            raise ValueError("Recovered version no longer confirms the active program")
    return {
        "generation": actual,
        "trial": trial,
        "staged": staged,
        "enabled": enabled,
        "digest": digest.hex(),
    }


async def revision(op):
    active = await active_revision(op)
    (media,) = struct.unpack("<I", (await op.request(offset=15)).data)
    return {"media": media, **active}


async def stage(op, image):
    for i in range(0, len(image), 128):
        await op.request(13, i, image[i : i + 128])


async def connect(op, image, *, before_activate=None):
    before = await revision(op)
    _, version, _, _, _, digest = live_x86.HEADER.unpack_from(image)
    if before["trial"]:
        raise ValueError("An earlier handoff is awaiting confirmation")
    if before["generation"] >= version:
        return before
    if not before["enabled"]:
        raise ValueError("Live release support unavailable on this boot")
    await stage(op, image)
    if before_activate:
        await before_activate()
    await op.request(13, 65535)
    candidate = await revision(op)
    check = await sample(op)
    if (
        candidate["generation"] != version
        or candidate["digest"] != digest.hex()
        or not candidate["trial"]
        or check["mode"]
        or check["error"]
    ):
        await op.request(13, 65533)
        raise ValueError("Runtime startup failed")
    await op.request(13, 65534, digest)
    after = await revision(op)
    if (
        after["trial"]
        or after["generation"] != version
        or after["digest"] != digest.hex()
    ):
        raise ValueError("Unconfirmed release")
    return after


async def run(args):
    with ble.key_session(args.session) as key:
        link = ble.Bluetooth(None)
        try:
            await link.reconnect()
            operator = ble.Operator(link, key)
            source = await identify(operator)
            if args.action == "connect":
                result = await connect(operator, release(key_path()))
            elif args.action == "version":
                result = await revision(operator)
            else:
                result = await operate(operator, args.action, args.values)
            print(
                json.dumps(
                    dict(source=source, retries=operator.retries, **result), indent=2
                )
            )
        finally:
            await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument(
        "action",
        nargs="?",
        default="connect",
        choices=(*CONTROLS, "status", "input", "descriptor", "connect", "version"),
    )
    parser.add_argument("values", nargs="*", type=lambda x: int(x, 0))
    asyncio.run(run(parser.parse_args()))
