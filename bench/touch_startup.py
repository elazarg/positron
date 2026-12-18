"""Cold boot the complete dashboard EFI before connecting a modeled peer."""

import argparse
import asyncio
import json
import tempfile
from contextlib import asynccontextmanager, contextmanager
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from bench.operator.progress import Progress
from bench.x86_ble import Peer, boot, check, panel
from harness import x86_ble as ble
from harness import x86_boot
from harness import x86_touch as touch
from harness.cockpit import render
from tools import live_x86, touch_observer, touch_startup, x86_media


def desktop(capture):
    # Hash only the map panel below the receiver status strip, before pairing.
    raw = capture()
    check(raw.startswith(b"P6\n1920 1080\n255\n"), "Unexpected resolution")
    pixels = raw.split(b"\n", 3)[3]
    return b"".join(
        pixels[3 * (y * 1920 + 26) : 3 * (y * 1920 + 1258)] for y in range(146, 774)
    )


async def pair(radio, capture):
    key = panel(capture())[0](0, 134, 32)
    check("?" not in key, "Expected the pairing screen")
    peer = Peer(radio)
    peer.connect()
    op = ble.Operator(peer, bytes.fromhex(key))
    check(await touch.identify(op) == touch_observer.BOOT_SOURCE, "Receiver mismatch")
    return op


@contextmanager
def guest(accel, image, files):
    base = x86_boot._argv

    def full(*args, **kwargs):
        argv = base(*args, **kwargs)
        argv[argv.index("VGA")] = "VGA,xres=1920,yres=1080"
        return argv

    with (
        patch.object(x86_boot, "_argv", full),
        boot(accel, image=image, files=files) as vm,
    ):
        yield vm


@asynccontextmanager
async def dashboard(tmp, accel):
    """Start the USB receiver with a disposable guest signing key."""
    key = tmp / "test.pem"
    live_x86.generate(key)
    loader, _ = touch_startup.assemble(tmp, key)
    files = {"UPDATE.PUB": live_x86.public(key), "AUDIO.KEY": bytes(range(16))}
    with guest(accel, x86_media.build(loader), files) as (radio, capture, press):
        radio.wait(lambda: radio.advertising, 50)
        await asyncio.sleep(1)
        press("f2")
        await asyncio.sleep(0.3)
        yield radio, await pair(radio, capture), capture, press


async def exercise(accel, loader, public):
    image = x86_media.build(loader)
    files = {"UPDATE.PUB": public, "AUDIO.KEY": bytes(range(16))}
    with guest(accel, image, files) as (radio, capture, press):
        radio.wait(lambda: radio.advertising, 50)
        await asyncio.sleep(1)
        before = desktop(capture)
        check(
            before.count(bytes.fromhex("69e2f4")) > 5000, "No dashboard before pairing"
        )
        press("tab")
        await asyncio.sleep(0.3)
        check(before != desktop(capture), "Offline Tab did not change the panel")
        press("tab")
        await asyncio.sleep(0.3)
        check(before == desktop(capture), "Offline Tab failed to restore the map")
        press("f2")
        await asyncio.sleep(0.3)
        op = await pair(radio, capture)
        version = await touch.revision(op)
        check(
            version["generation"] == 13
            and version["digest"] == touch_observer.GEN13_SHA
            and not version["trial"]
            and not version["staged"],
            "Unexpected boot runtime",
        )
        current = await render.status(op)
        check(
            current["frames"] == 1
            and not current["received"]
            and desktop(capture) == before,
            "Pairing did not restore the complete boot map",
        )
        check(await render.wifi_report(op) is None, "Stale Wi-Fi report")
        press("6")
        check((await render.focus(op))["pin"] == 6, "Cannot select the Wi-Fi device")
        press("esc")
        check(await render.keyboard(op) == "local pad", "Cannot enter local typing")
        press("esc")
        check(await render.keyboard(op) == "dashboard", "Cannot return to dashboard")
        edit = await Progress(op).report(
            "Wi-Fi", "unknown", "No radio test", "QEMU boot", "Check the link"
        )
        check(edit["effect"] == "applied" and edit["wifi_card"], "Progress failed")
        await op.transport.reconnect()
        check(
            await touch.revision(op) == version
            and (await render.status(op))["edits"] == 1
            and await render.wifi_report(op) == edit["wifi_card"],
            "Lost state across reconnect",
        )
        check(not op.transport.radio.replies, "Pending reply")

    with tempfile.TemporaryDirectory() as d:
        key = Path(d) / "control.pem"
        live_x86.generate(key)
        other = live_x86.public(key)
    with guest(accel, image, {"UPDATE.PUB": other}) as (radio, capture, _):
        radio.wait(lambda: radio.advertising, 50)
        await asyncio.sleep(1)
        op = await pair(radio, capture)
        fallback = await touch.revision(op)
        check(
            fallback["generation"] == 1
            and fallback["enabled"]
            and not fallback["trial"]
            and not fallback["staged"],
            "Unexpected fallback",
        )
    return {
        "accelerator": accel,
        "efi_sha256": sha256(loader).hexdigest(),
        "offline_panel_sha256": sha256(before).hexdigest(),
        "offline_tab_round_trip": True,
        "generation": version["generation"],
        "digest": version["digest"],
        "trial": version["trial"],
        "staged": version["staged"],
        "frames": current["frames"],
        "f2_pairing": True,
        "wifi_pin": True,
        "local_pad_round_trip": True,
        "wifi_edit_survived_reconnect": True,
        "other_public_key_generation": fallback["generation"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), required=True)
    parser.add_argument(
        "--readback",
        type=Path,
        help="Read the boot file and UPDATE.PUB from a mounted copy",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        if args.readback:
            loader = (args.readback / x86_media.PATH).read_bytes()
            public = (args.readback / "EFI/POSITRON/UPDATE.PUB").read_bytes()
            check(
                loader == (touch_startup.OUTPUT / x86_media.PATH).read_bytes(),
                "Readback differs from the local dashboard build",
            )
        else:
            key = Path(d) / "test.pem"
            live_x86.generate(key)
            loader, _ = touch_startup.assemble(Path(d), key)
            public = live_x86.public(key)
        result = asyncio.run(exercise(args.accel, loader, public))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
