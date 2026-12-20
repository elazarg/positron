"""Check both laptop profiles and signed USB stages in isolated QEMU boots."""

import argparse
import asyncio
import json
import tempfile
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from bench import touch_startup as boot
from bench import wifi_board as board
from bench import wifi_cache as cache
from bench import wifi_join as join
from bench import wifi_pair as pair
from bench import wifi_programs as programs
from bench.wifi_probe import PREDATOR
from bench.x86_ble import check
from harness import ble_art
from harness import x86_ble as ble
from harness import x86_touch as touch
from tools import (
    live_x86,
    touch_desktop,
    touch_observer,
    touch_startup,
    usb_programs,
    x86_ble_kit,
    x86_media,
    x86_radio,
)


async def refused(op, offset, data=b""):
    try:
        await op.request(ble.PAD_UPDATE, offset, data)
    except ValueError as error:
        if str(error).startswith("Gate rejected command."):
            return
        raise
    raise ValueError("Invalid stage or activation succeeded")


async def controls(tmp, op, key, prior):
    """Prove catalog entries still require a matching signature and body."""
    raw, _ = pair.program(tmp, prior)
    release = board.signed(key, pair.bind(raw, bytes(56)))
    request = usb_programs.compact(release, prior["receiver"])
    check(
        request and len(request) == usb_programs.HEADER + 56, "Missing pairing template"
    )
    stage = usb_programs.STAGE
    await refused(op, stage, request[:-1])
    await refused(op, stage, request + b"x")
    for field in (live_x86.HEADER.size, -1):
        damaged = bytearray(request)
        damaged[field] ^= 1
        await op.request(ble.PAD_UPDATE, stage, bytes(damaged))
        await refused(op, stage, request)  # Do not replace a pending stage.
        await refused(op, 65535)
        await op.request(ble.PAD_UPDATE, 65533)
        check(await board.ready(op) == prior, "Failed activation disturbed dashboard")
    report, timing = await board.trial(op, release, prior, page=38)
    check(
        report == bytes(33) and timing["upload_bytes"] == len(request),
        "Unexpected guest pairing trial",
    )
    # Explicitly use the legacy upload for the same signed release.
    report_full, full = await board.trial(
        op, release, await touch.revision(op), page=38
    )
    check(report_full == report and full["staging"] == "full", "Full upload differs")
    return {
        "bad_length_refused": True,
        "overlapping_stage_refused": True,
        "bad_signature_refused": True,
        "bad_binding_refused": True,
        "pairing_upload_bytes": timing["upload_bytes"],
        "pairing_full_bytes": full["upload_bytes"],
        "full_upload_agrees": True,
    }


async def station(tmp, op, key, prior):
    """Activate the exact resident release with a non-transmitting guest binding."""
    raw, meta = programs.loader("resident", catalog=True).build(tmp, prior)
    bound, _ = join.bind_catalog_guest(raw, "resident")
    release = board.signed(key, bound)
    request = usb_programs.compact(release, prior["receiver"])
    check(
        request and request == release[: usb_programs.HEADER] + bytes(len(join.MARKER)),
        "Missing resident template or wrong binding",
    )
    # The companion entry point must verify the reconstructed body too.
    damaged = request[:-1] + b"\x01"
    await op.request(ble.PAD_UPDATE, usb_programs.STAGE, damaged)
    await refused(op, board.COMPANION_START)
    await op.request(ble.PAD_UPDATE, 65533)
    check(await board.ready(op) == prior, "Failed companion disturbed dashboard")
    version, timing = await board.trial(op, release, prior, page=14, companion=True)
    check(
        version == join.RESIDENT_VERSION.to_bytes(4, "little")
        and timing["staging"] == "usb"
        and timing["upload_bytes"] == len(request),
        "Wrong station or unexpected full upload",
    )
    return {
        "trial": meta["trial"],
        "template_header_sha256": meta["header_sha256"],
        "bytes": timing["bytes"],
        "upload_bytes": timing["upload_bytes"],
        "staging": timing["staging"],
        "bad_binding_refused": True,
    }


async def verify_profile(tmp, op, key, profile, accel):
    prior = await board.ready(op)
    result = await cache.transfer(tmp, op, key, accel, limit=0)
    seeded = profile.name == boot.PREDATOR.name
    check(
        result["initial_matches"] == (cache.PARTS if seeded else 0)
        and not result["sent"]
        and result["whole_verified"] == seeded
        and result["upload_bytes"] == usb_programs.HEADER,
        "Wrong cold firmware cache",
    )
    check(
        result["restored"] and result["view_selection_and_mouse_preserved"],
        f"Dashboard did not return intact ({result['dashboard_changes']})",
    )
    tests = await controls(tmp, op, key, prior)
    service = await station(tmp, op, key, prior)
    check(
        await board.ready(op) == prior and op.retries == 0,
        "Guest did not return cleanly",
    )
    return {
        "cache": result,
        "controls": tests,
        "station": service,
        "retries": op.retries,
    }


def inputs(tmp, readback, *, desktop=False):
    """Only public files from the stick enter the guest. It gets a fake root."""
    record_path = usb_programs.DESKTOP_MANIFEST if desktop else usb_programs.MANIFEST
    output = touch_desktop.OUTPUT if desktop else touch_startup.PRELOAD_OUTPUT
    manifest = json.loads(record_path.read_text())
    bluetooth = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
    bluetooth[ble_art.NAME] = ble_art.encode(ble_art.theme())
    if readback:
        loader = (readback / x86_media.PATH).read_bytes()
        root = readback / "EFI/POSITRON"
        public = (root / "UPDATE.PUB").read_bytes()
        check(
            loader == (output / x86_media.PATH).read_bytes()
            and public == live_x86.public(touch.key_path()),
            "Readback differs from the local build",
        )
        files = {name: (root / name).read_bytes() for name in bluetooth}
        check(files == bluetooth, "Bluetooth firmware or startup art mismatch")
    else:
        if desktop:
            key = touch.key_path()
            loader, record = touch_desktop.assemble(tmp, key)
            public = live_x86.public(key)
            check(
                loader == (output / x86_media.PATH).read_bytes(),
                "Local desktop differs",
            )
        else:
            loader, record, public = boot.candidate(tmp, preload=True)
        check(record == manifest, "Update the reviewed build record")
        files = bluetooth
    check(sha256(loader).hexdigest() == manifest["efi_sha256"], "Unreviewed boot image")
    image = x86_radio.checked_input(Path("/lib/firmware"), *PREDATOR)
    check(loader.count(image) == 1, "Missing firmware")
    return loader, public, files


async def exercise(tmp, accel, loader, public, files, profile, screens):
    async def verify(op):
        return await verify_profile(tmp, op, touch.key_path(), profile, accel)

    return await boot.exercise(
        accel,
        loader,
        public,
        profile=profile,
        firmware=files,
        verify=verify,
        screens=screens,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument(
        "--readback", type=Path, help="Use public files from this mounted USB volume"
    )
    parser.add_argument(
        "--screens",
        type=Path,
        help="Save pre-pairing QMP screenshots in this directory",
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="Check the current desktop and the existing station catalog",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        source = inputs(tmp, args.readback, desktop=args.desktop)
        results = []
        for accel in ("kvm", "tcg") if args.accel == "both" else (args.accel,):
            for profile in (boot.PREDATOR, boot.THINKPAD):
                if args.desktop:
                    profile = replace(profile, receiver=touch_observer.DESKTOP_SOURCE)
                results.append(
                    asyncio.run(exercise(tmp, accel, *source, profile, args.screens))
                )
        print(
            json.dumps({"readback": bool(args.readback), "guests": results}, indent=2)
        )


if __name__ == "__main__":
    main()
