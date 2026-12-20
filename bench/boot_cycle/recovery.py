"""Cold boot independent copies of confirmed, damaged and read-only media."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from bench import touch_startup as startup
from bench import wifi_board
from bench.boot_cycle import media, rehearse
from bench.cockpit_witness import WHITE, reader
from bench.x86_ble import check
from tools import live_x86, touch_observer, x86_ble_kit
from tools.boot_cycle import build, release


def published(seal, key, previous, current, *, trial):
    arena = bytearray(build.blank(seal))
    for slot, image in enumerate((previous, current)):
        kind = build.TRIAL if slot and trial else build.KEEP
        record = build.record(key, image, slot + 1, slot, kind)
        head = 512 * (1 + slot)
        arena[head : head + len(record)] = record
        start = build.payload(slot)
        arena[start : start + len(image)] = image
    return arena


async def cases(accel, key, base, previous, current, files):
    public = live_x86.public(key)
    seal = build.marker(public, bytes(range(32)))
    manager = build.selector(base, public, seal)
    old = touch_observer.PREVIEW_SOURCE
    results = []
    # Both slots and the immutable fallback have distinct receiver IDs.
    # A trial that cannot be consumed must never be started.
    for case, expected, flip in (
        ("confirmed", release.TARGET, None),
        ("thinkpad", release.TARGET, None),
        ("bad_signature", old, 1024 + 56),
        ("bad_payload", old, build.payload(1) + len(current) - 1),
        ("read_only_trial", old, None),
        ("wrong_end_marker", release.BASE, build.FILE_SIZE - 512),
    ):
        profile = startup.THINKPAD if case == "thinkpad" else startup.PREDATOR
        arena = published(seal, key, previous, current, trial=case == "read_only_trial")
        if flip is not None:
            arena[flip] ^= 1
        raw, _ = media.image(manager, base, public, arena, files=files)
        with media.guest(
            accel,
            raw,
            files=files,
            revision=profile.revision,
            height=profile.height,
            readonly=case == "read_only_trial",
        ) as (radio, capture, _press, usb, internal):
            original = internal.read_bytes()
            radio.wait(lambda: radio.advertising, 60)
            await asyncio.sleep(0.75)
            read = reader(profile.viewport(capture()))
            check(
                read(29, 68, len(profile.name), WHITE, 2) == profile.name.upper(),
                "Wrong laptop profile",
            )
            if expected == release.TARGET:
                rehearse.check_label(profile.viewport(capture()))
            op = await startup.connect(radio, expected)
            prior = await wifi_board.ready(op)
            writes, _ = rehearse.stats(radio)
            check(not writes and usb.read_bytes() == raw, "Changed USB during recovery")
            check(internal.read_bytes() == original, "Changed virtual NVMe")
            results.append(
                {
                    "case": case,
                    "profile": profile.name,
                    "receiver": prior["receiver"],
                    "version": release.version(expected),
                    "usb_unchanged": True,
                    "nvme_unchanged": True,
                    "nvme_write_or_discard_attempts": 0,
                    "retries": op.retries,
                }
            )
    return {"accelerator": accel, "boots": results}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        key = Path(d) / "guest.pem"
        live_x86.generate(key)
        images = [
            build.desktop(key, r)[0]
            for r in (release.BASE, touch_observer.PREVIEW_SOURCE, release.TARGET)
        ]
        files = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
        print(json.dumps(await cases(args.accel, key, *images, files), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
