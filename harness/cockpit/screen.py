"""Sleep or wake a confirmed Predator backlight without suspending the machine."""

import argparse
import asyncio
import json
import struct
from pathlib import Path

from harness import x86_ble as ble
from harness import x86_touch as touch
from tools import touch_observer


async def reading(op):
    fields = (
        "gpu",
        "pch",
        "stage",
        "control",
        "period",
        "saved",
        "duty",
        "asleep",
        "idle",
        "wakes",
    )
    data = (await op.request(offset=21)).data
    if len(data) != 40:
        raise ValueError("Expected the PWM backlight report")
    result = dict(zip(fields, struct.unpack("<10I", data), strict=True))
    for name in ("gpu", "pch", "control"):
        result[name] = f"{result[name]:08X}"
    return result


async def control(op, command):
    receiver = await touch.identify(op)
    if receiver not in touch_observer.DASHBOARD_RECEIVERS:
        raise ValueError("Unexpected receiver")
    version = await touch.revision(op)
    if (
        version["digest"]
        != touch_observer.dashboard_digest(receiver, version["generation"])
        or version["trial"]
        or version["staged"]
    ):
        raise ValueError("Use the verified generation 11, 12 or 13 dashboard")
    before = await reading(op)
    if command == "status":
        return before
    if command == "wake":
        await op.request(12, 16, b"\0")
        after = await reading(op)
        if after["asleep"] or after["idle"]:
            raise ValueError("Restore not confirmed")
        return after
    if command not in ("probe", "sleep"):
        raise ValueError("Unknown backlight action")
    if before["asleep"]:
        return before
    await op.request(12, 16, b"\1")
    ready = await reading(op)
    if command == "probe":
        return ready
    if ready["stage"] != 5 or not 0 < ready["duty"] <= ready["period"]:
        raise ValueError(f"No active supported backlight, report {ready}")
    await op.request(12, 16, b"\2")
    after = await reading(op)
    if not after["asleep"] or after["duty"] or not after["idle"] or not after["saved"]:
        raise ValueError(f"Backlight did not stay off, report {after}")
    return after


async def run(args):
    with ble.key_session(args.session) as key:
        link = ble.Bluetooth(None)
        try:
            await link.reconnect()
            result = await control(ble.Operator(link, key), args.command)
            print(json.dumps(result, indent=2))
        finally:
            await link.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("session", type=Path)
    cli.add_argument(
        "command",
        choices=("probe", "status", "sleep", "wake"),
        default="status",
        nargs="?",
    )
    asyncio.run(run(cli.parse_args()))
