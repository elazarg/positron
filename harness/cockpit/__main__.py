"""Display a verified, native POSITRON hardware observer on the running Predator."""

import argparse
import asyncio
import json
import time
from pathlib import Path

from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import render, state
from tools import touch_observer


def event(text):
    return {"at": time.time(), "text": text, "state": "active"}


async def prepare(op, key, version, device):
    """Start the measured Synaptics path after a new boot of this receiver."""
    if (
        device["controllers"][:2] != ["8086:A368", "8086:A369"]
        or "SYNA7DB5" not in device["names"]
    ):
        raise ValueError("Different hardware inventory. Inspect the touchpad first.")
    if version["generation"] > 6:
        raise ValueError(
            "A newer runtime is active. Inspect it before configuring hardware."
        )
    driver, metadata = touch_observer.package(key, 6)
    version = await touch.connect(op, driver)
    if version["digest"] != metadata["sha256"]:
        raise ValueError("Unexpected control runtime")
    found = await touch.operate(op, "probe", [1, 1])
    if not found["ready"]:
        raise ValueError(f"Unable to identify I2C pad, error {found['error']}")
    if (await op.request(offset=3)).data[20:24] != bytes.fromhex("cb0641cd"):
        raise ValueError("Unexpected product on I2C 1")
    for command in ("wake", "reset"):
        result = await touch.operate(op, command, [])
        if result["error"]:
            raise ValueError(f"HID {command} failed")
        await asyncio.sleep(0.25)
    return await touch.sample(op)


async def display(
    op, key, *, next_step="Tab for performance", events=None, note=None, release=None
):
    events = [] if events is None else events
    if await touch.identify(op) != touch_observer.SOURCE:
        raise ValueError("Display requires the original live receiver layout")
    signed, build = release or touch_observer.package(key)
    first = await touch.revision(op)
    if first["trial"] or first["staged"] or first["generation"] > build["generation"]:
        raise ValueError("Existing update or newer runtime. Inspect before drawing.")
    device = await touch.sample(op)
    if first["generation"] < 6 or (
        first["generation"] == 6 and (not device["ready"] or device["mode"] != 4)
    ):
        device = await prepare(op, key, first, device)
    if (device["bus"], device["device"], device["ready"]) != (1, 44, 1):
        raise ValueError("Start and verify Synaptics HID on I2C 1 first")
    descriptor = (await op.request(offset=3)).data
    if (
        len(descriptor) != 30
        or descriptor[20:24] != bytes.fromhex("cb0641cd")
        or descriptor[10:12] != b"\x40\0"
    ):
        raise ValueError("Unexpected HID device or report size")
    events.insert(0, event("Synaptics 06CB:CD41 on I2C 1"))
    if first["generation"] < build["generation"]:
        await touch.connect(op, signed)
    version = await touch.revision(op)
    if version["trial"] or version["digest"] != build["sha256"]:
        raise ValueError("No confirmed matching display runtime")
    events.insert(0, event(f"Runtime {version['generation']} verified in RAM"))
    await op.request(12, 8, descriptor)
    measured = await state.snapshot(op)
    events.insert(0, event("Hardware inventory refreshed"))
    if note:
        events.insert(0, event(note))
    measured.update(
        target="Predator",
        model="Acer PH315-52",
        operator="ThinkPad",
        link="online",
        events=events[:4],
        next=next_step,
    )
    start = time.monotonic()
    result = await render.render(op, measured)
    result["draw_and_verify_s"] = round(time.monotonic() - start, 3)
    after = await touch.sample(op)
    if after["mode"] != 4 or after["error"]:
        raise ValueError(f"Pointer error {after['error']}")
    return {
        "build": build,
        "display": result,
        "state": measured,
        "retries": op.retries,
        "pointer_active": True,
        "changed_reports": after["packets"],
    }


async def run(args):
    with ble.key_session(args.session) as key:
        link = ble.Bluetooth(None)
        try:
            await link.reconnect()
            op = ble.Operator(link, key)
            if args.partial or args.metrics or args.stream:
                current = await render.status(op)
                if not current["frames"]:
                    raise ValueError("Load the dashboard first")
                if args.metrics:
                    print(json.dumps(current, indent=2))
                if args.partial:
                    data = render.update(
                        now=args.now, next_step=args.next, note=args.note
                    )
                    print(json.dumps(await render.text(op, data)))
                if args.stream:
                    while True:
                        try:
                            line = await asyncio.to_thread(input)
                        except EOFError:
                            break
                        if line:
                            print(
                                json.dumps(
                                    await render.text(
                                        op, render.update(**json.loads(line))
                                    )
                                ),
                                flush=True,
                            )
            else:
                data = await display(
                    op,
                    touch.key_path(),
                    next_step=args.next or "Tab for performance",
                    note=args.note,
                )
                print(json.dumps(data, indent=2), flush=True)
            while args.watch:
                await asyncio.sleep(15)
                print(json.dumps(await render.status(op)), flush=True)
        finally:
            await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("--partial", action="store_true")
    parser.add_argument("--note", help="Public operator event for the screen")
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Keep the link and resample every 15 seconds",
    )
    parser.add_argument("--next")
    parser.add_argument("--now")
    parser.add_argument(
        "--stream", action="store_true", help="Send one JSON text update per line"
    )
    parser.add_argument(
        "--metrics", action="store_true", help="Read local dashboard counters"
    )
    args = parser.parse_args()
    if args.now or args.next or args.note:
        args.partial = True
    asyncio.run(run(args))
