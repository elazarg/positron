"""Exercise hot insertion of read-only, synthetic FAT32 release media in QEMU."""

import argparse
import asyncio
import json
import tempfile
import time
from pathlib import Path
from struct import pack_into

from bench.touch_handoff import successor
from bench.x86_ble import Peer, boot, check, panel
from harness import x86_ble as ble
from harness import x86_touch as touch
from tools import build_x86


def specimen(path, package):
    # One-sector clusters, alternating FAT entries force a fragmented read.
    data = bytearray(512 * 100)
    pack_into("<HBHB", data, 11, 512, 1, 32, 2)
    pack_into("<II", data, 32, 100, 1)
    pack_into("<I", data, 44, 2)
    data[510:512] = b"\x55\xaa"
    start = 34 * 512
    data[start : start + 11] = b"POSITRONLIV"
    pack_into("<HI", data, start + 26, 3, len(package))
    for i in range(0, len(package), 512):
        cluster = 3 + i // 256
        pack_into("<I", data, 32 * 512 + 4 * cluster, cluster + 2)
        offset = start + (cluster - 2) * 512
        page = package[i : i + 512]
        data[offset : offset + len(page)] = page
    with path.open("wb") as f:
        f.seek(2048 * 512)
        f.write(data)


def insert(monitor, path, num):
    name = f"stick{num}"
    monitor.execute(
        "blockdev-add",
        **{
            "driver": "raw",
            "node-name": name,
            "read-only": True,
            "file": {"driver": "file", "filename": str(path)},
        },
    )
    monitor.execute(
        "device_add",
        driver="usb-storage",
        drive=name,
        id=f"plug{num}",
        bus="xhci.0",
        port="3",
        removable=True,
    )
    time.sleep(1.2)


async def exercise(accel, image, package, public):
    with (
        boot(accel, image=image, files={"UPDATE.PUB": public}) as (
            radio,
            capture,
            _press,
        ),
        tempfile.TemporaryDirectory() as td,
    ):
        peer = Peer(radio)
        peer.connect()
        op = ble.Operator(peer, bytes.fromhex(panel(capture())[0](0, 134, 32)))
        source = await touch.identify(op)
        initial = await touch.revision(op)
        await asyncio.sleep(0.5)
        states = []
        for i, blob in enumerate((package[:-1] + bytes([package[-1] ^ 1]), package)):
            path = Path(td) / f"volume{i}.img"
            specimen(path, blob)
            insert(radio.monitor, path, i)
            current = await touch.revision(op)
            check(
                current["media"] == 11 + i
                and current["generation"] == initial["generation"] + i,
                f"hot insertion {current}",
            )
            states.append(current)
            radio.monitor.execute("device_del", id=f"plug{i}")
            await asyncio.sleep(0.65)
        check((await touch.operate(op, "ps2", []))["mode"] == 3, "replacement I/O")
        return {
            "accel": accel,
            "source": source,
            "initial": initial,
            "corrupt": states[0],
            "installed": states[1],
            "ps2": True,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", default="tcg", choices=("tcg", "kvm"))
    args = parser.parse_args()
    image = build_x86.verified_image(touch=True)
    current = json.loads((build_x86.OUTPUT / "touch/manifest.json").read_text())
    package = successor(current["generation"] + 1)
    print(json.dumps(asyncio.run(exercise(args.accel, image, *package)), indent=2))
