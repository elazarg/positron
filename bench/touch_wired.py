"""Try and release the direct port 5 Logitech mouse on the original USB station."""

import asyncio
import json
import struct
from hashlib import sha256
from pathlib import Path

from bench import predator_inventory, touch_ports
from bench import wifi_board as board
from bench.x86_ble import check
from harness.cockpit import mouse
from tools import build_x86, kloc, live_x86, mouse_bytes, touch_observer

HEADER = "abe19b5774749a46b6a3ec330ad2a7717d68a6042588431b48511e3be1f03e7c"


def image():
    inputs = {
        name: (build_x86.SOURCE / name).read_bytes()
        for name in ("touch/pad.h", "touch/ports.S", "boot.h", "ble/seed.h")
    }
    source = Path(__file__).with_suffix(".c").read_bytes()
    inputs["touch/check.c"] = source
    driver = mouse_bytes.mouse_bytes(logitech=True)
    raw = touch_observer.link_dashboard(inputs, "touch/check.c", 79, driver)
    return raw, {
        "header_sha256": sha256(raw[: live_x86.HEADER.size]).hexdigest(),
        "mouse_sha256": sha256(driver).hexdigest(),
        "handoff_lines": predator_inventory.boot_lines(touch_observer.PRELOAD_SOURCE)
        + len(kloc.strip_c(source.decode())),
    }


async def observe(tmp, op, key, platform):
    before = await touch_ports.observe(tmp, op, key, platform)
    if platform == "physical":
        check(before["mouse"]["phase"] in (0, 4, 11), "Mouse already in use")
        check(
            any(
                row["port"] == 5 and row["speed"] == "low" and not row["resetting"]
                for row in before["connected"]
            ),
            "Expected a low-speed device on the known mouse port",
        )
    prior = await board.ready(op)
    check(prior["receiver"] == before["build"]["receiver"], "Receiver changed")
    raw, meta = image()
    check(meta["header_sha256"] == HEADER, "Unexpected mouse test")
    report, times = await board.trial(op, board.signed(key, raw), prior)
    phase, port, identity, packets, end = struct.unpack("<5I", report)
    check(await board.ready(op) == prior, "Dashboard did not return")
    check(await mouse.inspect(op) == before["mouse"], "Old driver changed")
    return {
        "before": before,
        "build": meta,
        "phase": phase,
        "port": port,
        "device": f"{identity & 65535:04X}:{identity >> 16:04X}" if identity else None,
        "reports": packets,
        "after_release": end,
        "restored": True,
        "retries": op.retries,
        **times,
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(touch_ports.main(observe, __doc__)), indent=2))
