"""Read two aggregate input samples from the provisioned Predator dashboard."""

import asyncio
import json

from bench import wifi_board
from bench.predator_note import predator
from bench.x86_ble import check
from harness import x86_touch as touch
from harness.cockpit import mouse, render
from tools import touch_observer


async def sample(op):
    pad = await touch.sample(op)
    wired = await mouse.inspect(op)
    detail = await render.details(op)
    focus = await render.focus(op)
    perf = await render.status(op)
    # Never record coordinates, button state, raw HID reports or typed text.
    return {
        "mouse": {**wired, "presses": focus["usb_presses"]},
        "touchpad": {
            **{key: pad[key] for key in ("mode", "error", "packets", "polls")},
            **{
                key: detail[key]
                for key in (
                    "requested_mode",
                    "mode_error",
                    "precision_reports",
                    "taps",
                    "button_presses",
                )
            },
        },
        "window": {
            key: perf[key] for key in ("windows", "window_ms", "polls_s", "mean_us")
        },
        "view": "stats" if perf["performance"] else "map",
        "switches": detail["flips"],
        "selections": focus["commits"],
    }


async def observe(op):
    prior = await wifi_board.ready(op)
    check(
        prior["receiver"]
        in (touch_observer.PRELOAD_SOURCE, *touch_observer.DESKTOP_BUILDS),
        "Expected a measured USB station",
    )
    first = await sample(op)
    await asyncio.sleep(1.4)
    second = await sample(op)
    check(await wifi_board.ready(op) == prior, "Dashboard changed between samples")
    return {
        "receiver": prior["receiver"],
        "generation": prior["generation"],
        "digest": prior["digest"],
        "samples": [first, second],
        "retries": op.retries,
    }


async def main():
    async with predator() as op:
        return await observe(op)


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main()), indent=2))
