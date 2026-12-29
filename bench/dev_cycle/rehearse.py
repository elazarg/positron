"""Confirmed dashboard to signed trial and back on a disposable paired volume."""

import argparse
import asyncio
import json
import secrets
import socket
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from bench import ble_usb, touch_startup
from bench.ble_usb import Controller
from bench.boot_cycle import media, operator, ovmf, rehearse, stall
from bench.input_lab.wire import Frame, check
from bench.input_radio import fixture
from bench.portable_boot import drivers, managed
from bench.portable_boot.guest import Guest
from bench.x86_ble import Peer
from tools.boot_cycle import build as slots
from tools.boot_cycle import release

from . import build, guest, pointer, preview, protocol, route, startup
from .watch import MapObserver


async def dashboard(radio, capture):
    return await managed.dashboard(
        radio, capture, touch_startup.PREDATOR, release.TARGET
    )


class Radio(fixture.Radio):
    # The native dashboard leaves a bulk IN posted indefinitely. UEFI's
    # synchronous poll instead has a short timeout and can cancel that IN.
    native = True
    worker = None

    def flush(self):
        if self.native:
            with self.lock:
                Controller.flush(self)
        else:
            super().flush()

    def wait(self, condition, seconds=10):
        if self.worker is None:
            return Controller.wait(self, condition, seconds)
        return super().wait(condition, seconds)


class TrialPeer(Peer):
    async def reconnect(self):
        self.radio.disconnect()
        # The simulated controller reuses handle 1. A delayed ATT packet
        # from the previous connection must not cross the disconnect.
        with self.radio.lock:
            self.radio.acl.clear()
            self.radio.replies.clear()
        self.connect()


@contextmanager
def live_radio(radio):
    # Native updates run synchronously. Once the guest restarts, service
    # USB independently of the central's ATT reads through the new UEFI app.
    radio.sock.settimeout(None)
    task = threading.Thread(target=radio.run, daemon=True)
    radio.native = False
    radio.worker = task
    task.start()
    try:
        yield
    finally:
        radio.done = True
        radio.sock.shutdown(socket.SHUT_RDWR)
        task.join(timeout=2)


async def stage(op, key, confirmed, image, usb, start, original, selected_boot):
    """Publish through the simulated dashboard and check both signed records."""
    async with operator.maintenance(op, key, development=True) as job:
        state = await job.status()
        check(
            (state["kind"], state["slot"], state["sequence"]) == (2, 1, 2),
            "Wrong initial dashboard",
        )
        receipt = await job.publish(confirmed, image)
        disk = usb.read_bytes()
        staged = disk[start : start + slots.FILE_SIZE]
        rehearse.verify_record(staged, confirmed, key, 2, 1, slots.KEEP)
        rehearse.verify_record(staged, image, key, 3, 0, slots.TRIAL)
        await job.select()
        selected = selected_boot()
        check(selected == (original | {"next": original["usb"]}), "Wrong BootNext")
        await job.reboot()
    return state, receipt, selected, disk


async def cycle(
    key, accel, kit, confirmed, image, output, *, short, drop_read=False, drop_map=False
):
    files, arena, fw = kit
    entry, _info = startup.profile(files)
    trace_key = secrets.token_bytes(16)
    raw, start = preview.disk(entry, arena, fw, trace_key)
    variables = guest.variables(raw) if short else None

    def selected_boot():
        return ovmf.selection(
            radio.variables.read_bytes(),
            expected_path=guest.device_path(raw) if short else ovmf.USB_PATH,
        )

    print(accel, "dashboard", flush=True)
    with (
        patch.object(ble_usb, "Controller", Radio),
        media.guest(
            accel, raw, revision=16, files=fw, witness=True, variable_store=variables
        ) as vm,
    ):
        radio, capture, _press, usb, internal = vm
        screen = Guest(radio.monitor, radio.work)
        before = internal.read_bytes()
        op = await dashboard(radio, capture)
        summary = await route.inspect(op, key)
        check(
            summary["route"]["short_match" if short else "exact"],
            f"Unexpected boot {summary['route']}",
        )
        print(accel, "USB entry checked", flush=True)
        original = selected_boot()
        check(original["next"] is None, "BootNext occupied")
        stall.resets(radio.monitor)
        print(accel, "publish", flush=True)
        state, receipt, selected, disk = await stage(
            op, key, confirmed, image, usb, start, original, selected_boot
        )
        staged = disk[start : start + slots.FILE_SIZE]
        print(accel, "restart", flush=True)
        with live_radio(radio):
            try:
                radio.wait(lambda: radio.advertising, 40)
                events = stall.resets(radio.monitor)
                check(events == ["guest-reset"], "Did not observe guest reset")
                check(
                    selected_boot() == original,
                    "BootNext not cleared",
                )
                cleared = staged[:512] + bytes(512) + staged[1024:]
                check(
                    usb.read_bytes()[start : start + slots.FILE_SIZE] == cleared,
                    "Trial not consumed",
                )
                print(accel, "observe", flush=True)
                await asyncio.sleep(0.75)
                peer = TrialPeer(radio)
                peer.connect()
                link = MapObserver(peer, trace_key, reconnects=3)
                seen = Frame.read(await link.read(None))
                current = await protocol.identify(
                    link.monitor,
                    {
                        "sha256": slots.digest(image).hex(),
                        "sequence": 3,
                        "kind": 1,
                        "slot": 0,
                        "length": len(image),
                    },
                )
                check((seen.session, seen.cue) == (current.session, 10), "Missing menu")
                screen.save(output / "trial.png")
                print(accel, "plug", flush=True)
                final, mouse = await pointer.exercise(
                    screen, link, seen, output, drop_read=drop_read, drop_map=drop_map
                )
                check(not drop_read or peer.connections > 1, "Missing reconnect")
                print(accel, "finish", flush=True)
                await protocol.finish(link.monitor, final)
                radio.native = True
                op = await dashboard(radio, capture)
                print(accel, "returned", flush=True)
                check(not stall.resets(radio.monitor), "Extra reboot during return")
                async with operator.maintenance(op, key, development=True) as job:
                    restored = await job.status()
                    for field in ("slot", "kind", "sequence", "sha256"):
                        check(
                            restored[field] == state[field],
                            "The confirmed version did not return",
                        )
                    check(
                        not restored["kind_a"]
                        and not restored["seq_a"]
                        and not restored["selected"],
                        "Trial survived",
                    )
                check(
                    usb.read_bytes()[start : start + slots.FILE_SIZE] == cleared,
                    "Return changed the slots",
                )
                check(
                    selected_boot() == original,
                    "Boot order changed",
                )
                writes, reads = rehearse.stats(radio)
                check(internal.read_bytes() == before, "Internal drive changed")
                return {
                    "accelerator": accel,
                    "route": summary["route"],
                    "qemu": radio.monitor.greeting["QMP"]["version"]["qemu"],
                    "firmware_next": [None, selected["next"], None],
                    "usb_option": original["usb"],
                    "boot_order_unchanged": True,
                    "resets": events,
                    "confirmed": {
                        "version": release.version(release.TARGET),
                        "slot": restored["slot"],
                        "sequence": restored["sequence"],
                        "kind": restored["kind"],
                        "sha256": restored["sha256"],
                    },
                    "trial": current.public(),
                    "pointer": mouse,
                    "dropped_read": drop_read,
                    "dropped_map_read": drop_map,
                    "observer_connections": peer.connections,
                    "returned_without_reset": True,
                    "trial_consumed": True,
                    "usb_write_bytes": writes,
                    "internal_read_bytes": reads,
                    "internal_identical": True,
                    "internal_write_or_discard_attempts": 0,
                    "patch_bytes": receipt["changed_bytes_sent"],
                }
            except Exception:
                print(
                    "state",
                    radio.stats,
                    radio.interrupt,
                    len(radio.acl),
                    len(radio.receives),
                    len(radio.events),
                    radio.commands[-7:],
                )
                screen.save(output / "failure.png")
                raise


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument(
        "--full-path", action="store_true", help="Use QEMU's ordinary full USB path"
    )
    parser.add_argument(
        "--drop-read", action="store_true", help="Lose one observer read after hotplug"
    )
    parser.add_argument(
        "--drop-map-read",
        action="store_true",
        help="Lose the click receipt and follow R to the menu",
    )
    args = parser.parse_args()
    dest = args.output
    dest.mkdir(parents=True)
    image, manifest = build.bundle()
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "guest.pem"
        images, kit = drivers.synthetic(key)
        for a in ("kvm", "tcg") if args.accel == "both" else [args.accel]:
            path = dest / a
            path.mkdir()
            rows.append(
                await cycle(
                    key,
                    a,
                    kit,
                    images[2],
                    image,
                    path,
                    short=not args.full_path,
                    drop_read=args.drop_read,
                    drop_map=args.drop_map_read,
                )
            )
    (dest / "checks.json").write_text(
        json.dumps({"manifest": manifest, "runs": rows}, indent=2) + "\n"
    )


if __name__ == "__main__":
    asyncio.run(main())
