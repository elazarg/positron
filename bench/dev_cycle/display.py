"""Remove the simulated observer radio while a learned map owns the screen."""

import argparse
import asyncio
import json
import re
import tempfile
from pathlib import Path
from unittest.mock import patch

from bench import ble_usb
from bench.boot_cycle import media, stall
from bench.input_lab import run
from bench.input_lab.wire import check
from bench.input_radio.protocol import Monitor
from bench.portable_boot import drivers
from bench.portable_boot.guest import Guest
from bench.portable_boot.observe import Screen, wait
from bench.x86_ble import Peer
from tools.boot_cycle import build as slots

from . import controller, dwell, guest, motion, protocol, rehearse


def changed_rows(before, after):
    check((before.width, before.height) == (after.width, after.height), "Mode changed")
    stride = before.width * 3
    return [
        y
        for y in range(before.height)
        if before.pixels[y * stride : (y + 1) * stride]
        != after.pixels[y * stride : (y + 1) * stride]
    ]


def devices(vm):
    text = vm.qmp.execute("human-monitor-command", **{"command-line": "info usb"})
    # A disconnected usb-redir endpoint may still be listed at address 0.
    return set(re.findall(r"Device (\d+\.[1-9]\d*), Port ([\d.]+),", text))


async def exercise(accel, key, kit, image, version, output):
    raw, at, arena, trace_key = dwell.one_shot(key, kit, image)
    output.mkdir(parents=True)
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
        radio, _, _, stick, internal = vm
        old = internal.read_bytes()
        with rehearse.live_radio(radio):
            radio.wait(lambda: radio.advertising, 60)
            await asyncio.sleep(0.75)
            peer = Peer(radio)
            peer.connect()
            observer = await Monitor.open(peer, trace_key)
            receipt = await protocol.identify(observer, controller.expected(image))
            screen = Guest(radio.monitor, radio.work)
            motion.select_processor(screen, version, output)
            await asyncio.sleep(0.4)
            before = Screen(screen.capture())
            check(before.home(version) and before.selected("PROCESSOR"), "Initial map")
            print(accel, version, "removing simulated radio", flush=True)
            with_radio = devices(screen)
            # usb_redir_device_disconnect on this simulated USB peer only.
            radio.send(2)
            await asyncio.sleep(3)
            after = Screen(screen.capture())
            screen.save(output / "removed.png")
            without_radio = devices(screen)
            print("addressed USB devices", with_radio, without_radio, flush=True)
            rows = changed_rows(before, after)
            print("changed rows", rows, flush=True)
            for _ in range(2):
                screen.mouse(-80, 0)
            run.click(screen)
            wait(screen.capture, lambda s: s.selected("BLUETOOTH"), "second click")
            second = Screen(screen.capture())
            screen.save(output / "second.png")
            screen.press("r")
            wait(
                screen.capture,
                lambda s: s.says(20, 55, "Choose one input", size=2),
                "menu",
            )
            await asyncio.sleep(1)
            screen.save(output / "menu.png")
            menu = Screen(screen.capture())
            check(menu.says(20, 55, "Choose one input", size=2), "Refresh failed")
            check(
                without_radio < with_radio and len(with_radio - without_radio) == 1,
                "Expected exactly one USB removal",
            )
            check(not stall.resets(radio.monitor), "Unexpected reboot")
            check(internal.read_bytes() == old, "Internal fixture changed")
            check(
                stick.read_bytes()[at : at + slots.FILE_SIZE]
                == arena[:512] + bytes(512) + arena[1024:],
                "Unexpected slot change",
            )
            return {
                "version": version,
                "accelerator": accel,
                "sha256": receipt.sha256,
                "size": [before.width, before.height],
                "changed_rows": rows,
                "map_after_removal": after.home(version),
                "map_after_click": second.home(version),
                "second_click": second.selected("BLUETOOTH"),
                "usb_devices": [len(with_radio), len(without_radio)],
                "after_refresh": "input menu",
                "internal_identical": True,
                "trial_consumed": True,
            }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    images = [dwell.trial_image(path) for path in (args.reference, None)]
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "guest.pem"
        _, kit = drivers.synthetic(key)
        for accel in ("kvm", "tcg") if args.accel == "both" else [args.accel]:
            for image, manifest in images:
                version = manifest["version"]
                row = await exercise(
                    accel, key, kit, image, version, args.output / accel / version
                )
                rows.append(row)
                (args.output / "checks.json").write_text(
                    json.dumps(rows, indent=2) + "\n"
                )
                if version == images[-1][1]["version"]:
                    check(
                        not row["changed_rows"] and row["map_after_click"],
                        "Map overwritten",
                    )


if __name__ == "__main__":
    asyncio.run(main())
