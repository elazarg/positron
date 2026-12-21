"""Leave an authentic one-use USB trial idle past the firmware boot timeout."""

import argparse
import asyncio
import json
import secrets
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from bench import ble_usb
from bench.boot_cycle import media, operator, stall
from bench.boot_cycle import rehearse as boot
from bench.input_lab import build as lab
from bench.input_lab.wire import check
from bench.input_radio.protocol import Monitor
from bench.portable_boot import drivers
from bench.portable_boot.guest import Guest
from bench.x86_ble import Peer
from tools.boot_cycle import build as slots

from . import build, controller, guest, motion, preview, protocol, rehearse, startup


def trial_image(reference):
    if reference is None:
        return build.bundle()
    baseline = Path(__file__).parents[1] / "results/input-radio/v0.13.13/cycle.json"
    recorded = json.loads(baseline.read_text())["manifest"]
    with patch.object(lab, "VERSION", recorded["version"]):
        image, manifest = build.bundle(reference)
    check(manifest == recorded, "The reference must reproduce the v0.13.13 trial")
    return image, manifest


def verify(row, seconds):
    check(
        row["idle_seconds"] >= seconds
        and not row["resets_while_idle"]
        and row["finish_acknowledged"],
        "The trial did not remain available for the entire interval",
    )
    if "motion" in row:
        stats = row["trial"]["map"]
        check(
            row["motion"]["map_visible"]
            and row["motion"]["second_click"]
            and stats["exit"] == "refresh"
            and stats["frames"] >= 5
            and 1 <= stats["max_batch"] <= 64,
            "The trial did not handle the mouse burst",
        )


def one_shot(key, kit, image):
    files, initial, fw = kit
    entry, _ = startup.profile(files)
    arena = bytearray(initial)
    arena[512:1024] = slots.record(key, image, 3, 0, slots.TRIAL).ljust(512, b"\0")
    start = slots.payload(0)
    arena[start : start + len(image)] = image
    trace_key = secrets.token_bytes(16)
    raw, at = preview.disk(entry, bytes(arena), fw, trace_key)
    return raw, at, arena, trace_key


async def dwell(accel, key, kit, image, hold, version, output, stress):
    raw, at, arena, trace_key = one_shot(key, kit, image)
    expected = controller.expected(image)
    with (
        patch.object(ble_usb, "Controller", rehearse.Radio),
        media.guest(
            accel,
            raw,
            revision=16,
            files=kit[2],
            witness=True,
            variable_store=guest.variables(raw),
        ) as vm,
    ):
        radio, capture, _, stick, internal = vm
        old = internal.read_bytes()
        with rehearse.live_radio(radio):
            radio.wait(lambda: radio.advertising, 60)
            await asyncio.sleep(0.75)
            peer = Peer(radio)
            peer.connect()
            observer = await Monitor.open(peer, trace_key)
            before = await protocol.identify(observer, expected)
            check(before.cue == 10, "Expected input menu")
            result = {}
            if stress:
                output.mkdir()
                print(accel, "mouse burst", flush=True)
                result["motion"] = motion.exercise(
                    Guest(radio.monitor, radio.work), version, output
                )
                print(result, flush=True)
                before = await protocol.identify(observer, expected)
                check(
                    before.cue == 10 and not before.on_map, "Expected menu after burst"
                )
                check(
                    before.last_card == (1 if result["motion"]["second_click"] else 2),
                    "Card disagreement",
                )
            radio.disconnect()
            slot = stick.read_bytes()[at : at + slots.FILE_SIZE]
            check(slot == arena[:512] + bytes(512) + arena[1024:], "Unconsumed trial")
            check(not stall.resets(radio.monitor), "Unexpected initial reset")
            print(accel, "idle at menu", flush=True)
            started = time.monotonic()
            events = []
            while time.monotonic() - started < hold:
                await asyncio.sleep(1)
                events = stall.resets(radio.monitor)
                if events:
                    break
            elapsed = round(time.monotonic() - started, 2)
            print(accel, "idle ended", elapsed, events, flush=True)
            if events:
                check(events == ["guest-reset"], "Unexpected reset source")
                radio.native = True
                # Do not mistake the previous lab's advertising flag for a new dashboard.
                radio.advertising = False
            else:
                peer.connect()
                observer = await Monitor.open(peer, trace_key)
                after = await protocol.identify(observer, expected)
                check(after == before, "Trial changed during wait")
                await protocol.finish(observer, after)
                radio.native = True
            op = await rehearse.dashboard(radio, capture)
            async with operator.maintenance(op, key, development=True) as job:
                returned = await job.status()
                check(
                    returned["slot"] == 1
                    and returned["sequence"] == 2
                    and returned["kind"] == slots.KEEP
                    and not returned["seq_a"]
                    and not returned["selected"],
                    "Did not return to confirmed B",
                )
            check(not stall.resets(radio.monitor), "Unexpected further reset")
            check(
                stick.read_bytes()[at : at + slots.FILE_SIZE] == slot, "Slots changed"
            )
            writes, reads = boot.stats(radio)
            check(internal.read_bytes() == old, "Internal fixture changed")
            return {
                **result,
                "accelerator": accel,
                "trial": before.public(),
                "idle_seconds": elapsed,
                "resets_while_idle": events,
                "finish_acknowledged": not events,
                "returned_slot": returned["slot"],
                "returned_sequence": returned["sequence"],
                "usb_write_bytes": writes,
                "internal_read_bytes": reads,
                "internal_write_or_discard_attempts": 0,
                "internal_identical": True,
            }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument("--seconds", type=int, default=315)
    parser.add_argument(
        "--reference",
        type=Path,
        help="Build and measure the recorded v0.13.13 source tree as a control",
    )
    parser.add_argument(
        "--motion",
        action="store_true",
        help="Drive the learned mouse before the idle test",
    )
    args = parser.parse_args()
    check(args.seconds > 0, "Positive hold time required")
    args.output.mkdir(parents=True)
    image, manifest = trial_image(args.reference)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "guest.pem"
        _, kit = drivers.synthetic(key)
        for accel in ("kvm", "tcg") if args.accel == "both" else [args.accel]:
            rows.append(
                await dwell(
                    accel,
                    key,
                    kit,
                    image,
                    args.seconds,
                    manifest["version"],
                    args.output / accel,
                    args.motion,
                )
            )
            report = {
                "version": manifest["version"],
                "requested_seconds": args.seconds,
                "runs": rows,
            }
            (args.output / "checks.json").write_text(
                json.dumps(report, indent=2) + "\n"
            )
            if not args.reference:
                verify(rows[-1], args.seconds)


if __name__ == "__main__":
    asyncio.run(main())
