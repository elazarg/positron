"""Cold boot the complete dashboard EFI before connecting a modeled peer."""

import argparse
import asyncio
import json
import tempfile
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from bench.cockpit_witness import DIM, HEADER, PITCH, WHITE, reader
from bench.operator.progress import Progress
from bench.x86_ble import Peer, boot, check, panel
from harness import x86_ble as ble
from harness import x86_boot
from harness import x86_touch as touch
from harness.cockpit import render
from tools import live_x86, touch_observer, touch_startup, x86_media


@dataclass(frozen=True)
class Profile:
    name: str = "Predator"
    height: int = 1080
    revision: int | str | None = None
    receiver: str = touch_observer.PAIRED_SOURCE

    def viewport(self, raw):
        prefix = f"P6\n1920 {self.height}\n255\n".encode()
        check(
            raw.startswith(prefix) and len(raw) == len(prefix) + self.height * PITCH,
            "Unexpected physical resolution",
        )
        start = len(prefix) + ((self.height - 1080) // 2) * PITCH
        return HEADER + raw[start : start + 1080 * PITCH]


PREDATOR = Profile("Predator", 1080, 16, touch_observer.PRELOAD_SOURCE)
THINKPAD = Profile("ThinkPad", 1200, "ax211", touch_observer.PRELOAD_SOURCE)


def map_pixels(raw):
    """The hardware map below the status strip, in logical viewport coordinates."""
    check(raw.startswith(HEADER), "Unexpected resolution")
    pixels = raw.split(b"\n", 3)[3]
    return b"".join(
        pixels[3 * (y * 1920 + 26) : 3 * (y * 1920 + 1258)] for y in range(146, 774)
    )


async def connect(radio, receiver=touch_observer.PAIRED_SOURCE):
    peer = Peer(radio)
    peer.connect()
    op = await ble.provisioned_operator(peer, bytes(range(16)))
    check(await touch.identify(op) == receiver, "Receiver mismatch")
    return op


async def recover(radio, capture, receiver=touch_observer.PAIRED_SOURCE):
    key = panel(capture())[0](0, 134, 32)
    check("?" not in key, "Expected the pairing screen")
    peer = Peer(radio)
    peer.connect()
    op = ble.Operator(peer, bytes.fromhex(key))
    check(await touch.identify(op) == receiver, "Receiver mismatch")
    return op


@contextmanager
def guest(accel, image, files, *, speaker=False, profile=Profile()):
    base = x86_boot._argv

    def full(*args, **kwargs):
        argv = base(*args, **kwargs)
        argv[argv.index("VGA")] = f"VGA,xres=1920,yres={profile.height}"
        return argv

    with (
        patch.object(x86_boot, "_argv", full),
        boot(
            accel, image=image, revision=profile.revision, files=files, speaker=speaker
        ) as vm,
    ):
        yield vm


@asynccontextmanager
async def dashboard(tmp, accel, *, preload=False):
    """Start the USB receiver with a disposable guest signing key."""
    key = tmp / "test.pem"
    live_x86.generate(key)
    loader, build = touch_startup.assemble(tmp, key, preload=preload)
    files = {"UPDATE.PUB": live_x86.public(key), "AUDIO.KEY": bytes(range(16))}
    with guest(accel, x86_media.build(loader), files) as (radio, capture, press):
        radio.wait(lambda: radio.advertising, 50)
        await asyncio.sleep(1)
        yield radio, await connect(radio, build["receiver"]), capture, press


async def exercise(
    accel,
    loader,
    public,
    *,
    profile=Profile(),
    firmware=None,
    verify=None,
    screens=None,
):
    """Test a copied EFI with a synthetic pairing root, never a physical USB device."""
    image = x86_media.build(loader)
    files = {**(firmware or {}), "UPDATE.PUB": public, "AUDIO.KEY": bytes(range(16))}
    extra = {}
    with guest(accel, image, files, speaker=True, profile=profile) as (
        radio,
        raw_capture,
        press,
    ):

        def current_map():
            return map_pixels(profile.viewport(raw_capture()))

        radio.wait(lambda: radio.advertising, 50)
        start = radio.pit.stat().st_size
        await asyncio.sleep(1)
        shot = raw_capture()
        viewport = profile.viewport(shot)
        before = map_pixels(viewport)
        read = reader(viewport)
        check(
            read(29, 68, len(profile.name), WHITE, 2) == profile.name.upper(),
            "Wrong hardware map",
        )
        if profile.revision is not None:
            check(
                radio.ddc == files[radio.firmware + ".DDC"] and radio.fragments > 0,
                "Wrong Bluetooth firmware",
            )
            label = (
                "INTEL CNVI / OFFLINE"
                if profile.name == "ThinkPad"
                else "9560 FW ON USB /"
            )
            check(read(493, 179, len(label), DIM) == label, "Wrong Wi-Fi card")
            if profile.name == PREDATOR.name:
                second = read(493, 189, 7, DIM)
                check(second == "OFFLINE", "Unexpected radio status")
                label += " " + second
            extra.update(
                machine=profile.name,
                height=profile.height,
                controller=profile.revision,
                firmware_fragments=radio.fragments,
                offline_wifi_label=label,
            )
        check(
            before.count(bytes.fromhex("69e2f4")) > 5000, "No dashboard before pairing"
        )
        if screens:
            # Save only the confirmed offline map, before pairing or recovery.
            screens.mkdir(parents=True, exist_ok=True)
            (screens / f"{accel}-{profile.name.lower()}.ppm").write_bytes(shot)
        press("tab")
        await asyncio.sleep(0.3)
        check(before != current_map(), "Offline Tab did not change the panel")
        press("tab")
        await asyncio.sleep(0.3)
        check(before == current_map(), "Offline Tab failed to restore the map")
        # Wait past the original pairing window. No keys or microphone
        # should be needed, and the speaker must have remained idle.
        await asyncio.sleep(30)
        check("pcspk_io_write" not in radio.pit.read_text()[start:], "Automatic tones")
        check(before == current_map(), "Unattended boot changed the map")
        peer = Peer(radio)
        peer.connect()
        for packet in (ble.CHALLENGE + b"0", ble.CHALLENGE[:-1], b"POS1\x01"):
            check(not await peer.transfer(packet), "Unexpected public reply")
        try:
            await ble.provisioned_operator(peer, bytes(16))
        except ValueError as error:
            check(str(error) == "Provisioning check failed", "Unexpected refusal")
        else:
            raise ValueError("Accepted the wrong provisioning key")
        check(before == current_map(), "Public challenge changed the panel")
        radio.disconnect()
        op = await connect(radio, profile.receiver)
        version = await touch.revision(op)
        check(
            version["generation"] == 13
            and version["digest"]
            == touch_observer.dashboard_digest(profile.receiver, 13)
            and not version["trial"]
            and not version["staged"],
            "Unexpected boot runtime",
        )
        current = await render.status(op)
        check(
            current["frames"] == 1
            and not current["received"]
            and current_map() == before,
            "Pairing did not restore the complete boot map",
        )
        check(await render.wifi_report(op) is None, "Stale Wi-Fi report")
        if verify:
            extra.update(await verify(op))
            check(before == current_map(), "Program checks changed the offline map")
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
        radio.disconnect()
        again = await connect(radio, profile.receiver)
        check(
            again.key == op.key
            and await render.wifi_report(again) == edit["wifi_card"],
            "Bluetooth pairing changed the session",
        )
        check(
            "pcspk_io_write" not in radio.pit.read_text()[start:],
            "Bluetooth played tones",
        )
        press("ctrl", "alt", "delete")
        radio.wait(lambda: radio.advertising, 5)
        peer.connect()
        check(
            radio.att(b"\x12\x09\x00\x80" + ble.CHALLENGE) == b"\x01\x12\x09\x00\x03",
            "Local takeover allowed pairing",
        )
        radio.disconnect()
        press("f2")
        await asyncio.sleep(2.7)
        check(
            "pcspk_io_write" in radio.pit.read_text()[start:], "No F2 speaker recovery"
        )
        recovery = await recover(radio, raw_capture, profile.receiver)
        check(recovery.key != op.key, "F2 did not replace the key")
        check(await touch.revision(recovery) == version, "Recovery changed generation")
        check(before == current_map(), "Recovery did not restore the map")
        challenge = await recovery.transport.transfer(ble.CHALLENGE)
        check(
            ble.challenge_key(bytes(range(16)), challenge[5:]) == recovery.key,
            "Recovery and Bluetooth keys disagreed",
        )

    with tempfile.TemporaryDirectory() as d:
        key = Path(d) / "control.pem"
        live_x86.generate(key)
        other = live_x86.public(key)
    with guest(
        accel, image, {**(firmware or {}), "UPDATE.PUB": other}, profile=profile
    ) as (radio, capture, press):
        radio.wait(lambda: radio.advertising, 50)
        await asyncio.sleep(1)
        peer = Peer(radio)
        peer.connect()
        check(not await peer.transfer(ble.CHALLENGE), "Unprovisioned challenge")
        radio.disconnect()
        press("f2")
        await asyncio.sleep(0.3)
        op = await recover(radio, capture, profile.receiver)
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
        "receiver": profile.receiver,
        **extra,
        "bluetooth_pairing_on_map": True,
        "silent_after_30_seconds": True,
        "speaker_on_f2": True,
        "recovery_key_matches": True,
        "wrong_root_refused": True,
        "unprovisioned_refused": True,
        "local_takeover_blocked_pairing": True,
        "repeated_pairing_preserved_card": True,
        "f2_pairing": True,
        "wifi_pin": True,
        "local_pad_round_trip": True,
        "wifi_edit_survived_reconnect": True,
        "other_public_key_generation": fallback["generation"],
    }


def candidate(tmp, *, preload=False):
    """Rebuild with the existing operator key and compare the local install files."""
    key = touch.key_path()
    root = touch_startup.PRELOAD_OUTPUT if preload else touch_startup.OUTPUT
    loader = (root / x86_media.PATH).read_bytes()
    manifest = json.loads((root / "manifest.json").read_text())
    rebuilt, build = touch_startup.assemble(tmp, key, preload=preload)
    check(loader == rebuilt and manifest == build, "Local dashboard build differs")
    return loader, build, live_x86.public(key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), required=True)
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--candidate",
        action="store_true",
        help="Rebuild and test the exact local dashboard EFI before USB installation",
    )
    source.add_argument(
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
        elif args.candidate:
            loader, build, public = candidate(Path(d))
        else:
            key = Path(d) / "test.pem"
            live_x86.generate(key)
            loader, build = touch_startup.assemble(Path(d), key)
            public = live_x86.public(key)
        if args.accel == "both":
            result = {
                "readback": bool(args.readback),
                "guests": [
                    asyncio.run(exercise(accel, loader, public))
                    for accel in ("kvm", "tcg")
                ],
            }
            if not args.readback:
                result["build"] = build
            if args.candidate:
                result["candidate_rebuilt"] = True
        else:
            result = asyncio.run(exercise(args.accel, loader, public))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
