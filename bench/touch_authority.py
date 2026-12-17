"""Test the signing authority and generation boundary of the Predator EFI in QEMU."""

import argparse
import asyncio
import json
import tempfile
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from bench import touch_observer as receiver
from bench import touch_usb
from bench.x86_ble import Peer, boot, check, panel
from harness import x86_ble as ble
from harness import x86_boot
from harness import x86_touch as touch
from tools import live_x86, touch_observer, x86_media

# Each row starts a fresh guest with one trusted public key. A6 is signed
# once and offered unchanged, including on the synthetic removable disk.
BOOTS = (
    ("A", ("ble:A6", "ble:A10", "ble:A10", "ble:A6", "usb:A6")),
    ("A", ("ble:A6",)),
    ("A", ("usb:A6",)),
    ("B", ("ble:A6", "usb:A6", "ble:B6")),
)


async def bluetooth(op, release, before):
    # connect() deliberately skips older or equal versions on the host.
    # Force the complete transfer so the *receiver* must decide.
    await touch.stage(op, release)
    staged = await touch.revision(op)
    check(staged == dict(before, staged=len(release)), "Incomplete staging")
    seq = op.state.next
    try:
        await op.request(13, 65535)
    except ValueError:
        if not (op.state and op.state.rejected and op.state.next == seq):
            raise
        check(await touch.revision(op) == staged, "Rejection changed the runtime")
        await op.request(13, 65533)  # discard only the staging buffer
        return False
    _, generation, _, _, _, digest = live_x86.HEADER.unpack_from(release)
    trial = await touch.revision(op)
    check(
        trial == dict(before, generation=generation, digest=digest.hex(), trial=1),
        "Unexpected trial",
    )
    await op.request(13, 65534, digest)
    return True


async def run_boot(accel, image, trusted, public, operations, blobs):
    with (
        tempfile.TemporaryDirectory() as tmp,
        boot(accel, image=image, files={"UPDATE.PUB": public}) as (radio, capture, _),
    ):
        peer = Peer(radio)
        peer.connect()
        op = ble.Operator(peer, bytes.fromhex(panel(capture())[0](0, 134, 32)))
        check(await touch.identify(op) == touch_observer.SOURCE, "Receiver mismatch")
        before = await touch.revision(op)
        check(
            before
            == {
                "media": 0,
                "generation": 1,
                "trial": 0,
                "staged": 0,
                "enabled": 1,
                "digest": bytes(32).hex(),
            },
            "Expected a fresh receiver",
        )
        result = {"trusted": trusted, "initial": before, "attempts": []}
        for operation in operations:
            path, label = operation.split(":")
            blob = blobs[label]
            _, generation, _, _, _, digest = live_x86.HEADER.unpack_from(blob)
            if path == "ble":
                accepted = await bluetooth(op, blob, before)
                after = await touch.revision(op)
            else:
                # At most one insertion per guest, after the first port scan.
                check(path == "usb" and not before["media"], "Unexpected transport")
                disk = Path(tmp) / "replay.img"
                touch_usb.specimen(disk, blob)
                await asyncio.sleep(0.5)
                touch_usb.insert(radio.monitor, disk, 0)
                after = await touch.revision(op)
                check(
                    after["media"] in (11, 12), "USB fixture failed before validation"
                )
                accepted = after["media"] == 12
            expected = label[0] == trusted and generation > before["generation"]
            check(accepted == expected, f"Wrong decision on {operation} for {trusted}")
            wanted = before.copy()
            if accepted:
                wanted.update(generation=generation, digest=digest.hex())
            if path == "usb":
                wanted.update(media=12 if accepted else 11)
            check(after == wanted, "Readback did not match release decision")
            result["attempts"].append(
                {
                    "operation": operation,
                    "signed_sha256": sha256(blob).hexdigest(),
                    "accepted": accepted,
                    "after": after,
                }
            )
            before = after
        return result


async def exercise(tmp, accel):
    loader = receiver.rebuild(tmp)
    image = x86_media.build(loader)
    keys = {tag: tmp / f"{tag}.pem" for tag in "AB"}
    for key in keys.values():
        live_x86.generate(key)
    public = {tag: live_x86.public(key) for tag, key in keys.items()}
    check(public["A"] != public["B"], "Expected distinct test keys")
    blobs = {}
    for label in ("A6", "A10", "B6"):
        blob, _ = touch_observer.package(keys[label[0]], int(label[1:]))
        blobs[label] = blob
    header = live_x86.HEADER.size
    start = header + live_x86.SIGNATURE
    check(
        blobs["A6"][:header] == blobs["B6"][:header]
        and blobs["A6"][start:] == blobs["B6"][start:]
        and blobs["A6"] != blobs["B6"],
        "Signer control must differ only in the signature",
    )
    base = x86_boot._argv

    def full(*a, **kw):
        args = base(*a, **kw)
        args[args.index("VGA")] = "VGA,xres=1920,yres=1080"
        return args

    boots = []
    with patch.object(x86_boot, "_argv", full):
        for trusted, operations in BOOTS:
            boots.append(
                await run_boot(
                    accel, image, trusted, public[trusted], operations, blobs
                )
            )
    return {
        "accel": accel,
        "receiver": receiver.RECEIVER,
        "efi_sha256": sha256(loader).hexdigest(),
        "modulus_sha256": {k: sha256(v).hexdigest() for k, v in public.items()},
        "headers": {k: v[:header].hex() for k, v in blobs.items()},
        "boots": boots,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        result = asyncio.run(exercise(Path(directory), args.accel))
        print(json.dumps(result, indent=2))
