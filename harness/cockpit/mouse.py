"""One raw mouse handoff on the installed Predator, or read its public result."""

import argparse
import asyncio
import json
import struct
from pathlib import Path

from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import render
from tools import touch_mouse, touch_observer

PHASES = (
    "Stopped",
    "Waiting for one port",
    "USB mouse active",
    "Controller or slot busy",
    "Port reset or speed",
    "Slot allocation",
    "Address assignment",
    "Device descriptor",
    "Unsupported HID layout",
    "Endpoint setup",
    "Boot protocol",
    "Mouse unplugged",
    "Input transfer",
    "Slot release uncertain",
)


async def inspect(op):
    phase, port, device, reports = struct.unpack(
        "<4I", (await op.request(offset=18)).data
    )
    return {
        "phase": phase,
        "description": PHASES[phase] if phase < len(PHASES) else "Unknown",
        "port": port,
        "device": f"{device & 65535:04X}:{device >> 16:04X}" if device else None,
        "reports": reports,
    }


async def run(args):
    with ble.key_session(args.session) as key:
        link = ble.Bluetooth(None)
        try:
            await link.reconnect()
            op = ble.Operator(link, key)
            receiver = await touch.identify(op)
            if receiver not in touch_observer.DASHBOARD_RECEIVERS:
                raise ValueError("Wrong receiver")
            version = await touch.revision(op)
            desktop = receiver in touch_observer.DESKTOP_BUILDS
            if desktop and (
                version["generation"] != 13
                or version["digest"] != touch_observer.dashboard_digest(receiver, 13)
                or not version["enabled"]
                or version["staged"]
            ):
                raise ValueError("Expected the installed desktop")
            result = {}
            if args.action == "install":
                from harness.cockpit import __main__ as cockpit

                if version["generation"] != 8 or version["digest"] != touch_mouse.BASE:
                    raise ValueError("Expected the measured generation 8 dashboard")
                release = touch_mouse.package(touch.key_path(), args.base)
                result = await cockpit.display(
                    op,
                    touch.key_path(),
                    release=release,
                    next_step="Try the USB mouse",
                    note="Raw USB mouse extension loaded",
                )
                print(json.dumps(result, indent=2), flush=True)
                await render.text(
                    op,
                    render.update(
                        now="Starting USB mouse", next_step="Watch for amber motion"
                    ),
                )
                await op.request(12, 12)
                await asyncio.sleep(1)
            elif version["generation"] not in (9, 10, 11, 12, 13) or version["trial"]:
                raise ValueError("Expected a confirmed mouse runtime")
            elif args.action == "start":
                await op.request(12, 12)
                await asyncio.sleep(0.6)
            elif args.action == "stop":
                await op.request(12, 13)
            mouse = await inspect(op)
            # The desktop owns its input cards and recovery instructions. Preserve
            # the operator's current task, next action and activity log.
            if not desktop and args.action != "status":
                msg = mouse["description"]
                task = (
                    "Move the wired mouse"
                    if mouse["phase"] == 2
                    else "Reconnect wired mouse"
                    if mouse["phase"] == 1
                    else "Review USB status"
                )
                await render.text(op, render.update(now=msg, next_step=task, note=msg))
            print(
                json.dumps(
                    {
                        "mouse": mouse,
                        "metrics": await render.status(op),
                        "retries": op.retries,
                    },
                    indent=2,
                )
            )
        finally:
            await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument(
        "action",
        choices=["install", "status", "start", "stop"],
        default="status",
        nargs="?",
    )
    parser.add_argument("--base", type=Path, default=Path("build/touch/observer8.live"))
    asyncio.run(run(parser.parse_args()))
