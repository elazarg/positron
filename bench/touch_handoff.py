"""Verify signed live releases over a modeled radio, including interrupted trials."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from bench.x86_ble import Peer, boot, check, panel
from harness import x86_ble as ble
from harness import x86_touch as touch
from tools import build_x86, live_x86


def successor(generation):
    with (
        tempfile.TemporaryDirectory() as out,
        patch.object(build_x86, "OUTPUT", Path(out)),
    ):
        build_x86.build(touch=True, generation=generation)
        key = Path(out) / "test.pem"
        live_x86.generate(key)
        return touch.release(key), live_x86.public(key)


async def exercise(accel, image, package, public):
    with boot(accel, image=image, files={"UPDATE.PUB": public}) as (
        radio,
        capture,
        _press,
    ):
        peer = Peer(radio)
        peer.connect()
        op = ble.Operator(peer, bytes.fromhex(panel(capture())[0](0, 134, 32)))
        source = await touch.identify(op)
        initial = await touch.revision(op)
        check(initial["enabled"] and not initial["trial"], "no release banks")
        await touch.stage(op, package[:128])
        await peer.reconnect()
        with tempfile.TemporaryDirectory() as td:
            other = Path(td) / "other.pem"
            live_x86.generate(other)
            wrong = live_x86.sign(other, package[:56])
        for broken in (
            None,
            package[:56] + wrong + package[312:],
            package[:56] + bytes(256) + package[312:],
            package[:-1] + bytes([package[-1] ^ 1]),
        ):
            if broken:
                await touch.stage(op, broken)
            try:
                await op.request(13, 65535)
            except ValueError as exc:
                check("rejected" in str(exc), "unexpected failure")
            else:
                raise ValueError("accepted bad update")
            check(
                (await touch.revision(op))["generation"] == initial["generation"],
                "bad install",
            )
        await touch.stage(op, package)
        await op.request(13, 65535)
        trial = await touch.revision(op)
        check(trial["trial"] == 1, "no trial")
        await peer.reconnect()
        restored = await touch.revision(op)
        check(restored == initial, "link rollback")
        await touch.stage(op, package)
        await op.request(13, 65535)
        check((await touch.revision(op))["trial"] == 1, "missing timeout trial")
        await asyncio.sleep(21)
        check(await touch.revision(op) == initial, "timeout rollback")
        updated = await touch.connect(op, package)
        await peer.reconnect()
        check(await touch.connect(op, package) == updated, "repeat install")
        await touch.stage(op, package)
        try:
            await op.request(13, 65535)
        except ValueError as exc:
            check("rejected" in str(exc), "unexpected stale error")
        else:
            raise ValueError("replayed generation")
        await op.request(13, 65533)
        check((await touch.operate(op, "ps2", []))["mode"] == 3, "new runtime I/O")
        return {
            "accel": accel,
            "source": source,
            "initial": initial,
            "trial": trial,
            "restored": restored,
            "updated": updated,
            "rejected": [
                "short",
                "wrong signer",
                "bad signature",
                "bad body",
                "stale version",
            ],
            "timeout_rollback": True,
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
