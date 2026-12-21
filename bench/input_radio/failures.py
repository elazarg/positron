"""Observe that the input task survives a failed or disappearing radio."""

import secrets

from bench.input_lab import peer, run
from bench.input_lab.wire import check
from bench.portable_boot.guest import guest

from . import build, fixture


def negative(files, accel, dest, case, *, blobs=None):
    from .run import record

    key = None if case == "no-key" else secrets.token_bytes(16)
    image = build.guest_image(files, key)
    revision = {"no-firmware": 16, "other": "unsupported", "split": "ax211-alt"}.get(
        case
    )
    labels = {
        "no-key": "BT NEEDS TRACE.KEY",
        "no-firmware": "BT ERROR 00000421",
        "no-random": "BT NO RANDOM OR CLOCK",
        "other": "BT NO RADIO",
        "split": "BT ADVERTISING",
        "removed": "BT ADVERTISING",
    }

    def factory(sock):
        return fixture.Radio(sock, revision, blobs)

    with (
        guest(image, accel, 1280, 800, mouse=True, rdrand=case != "no-random") as vm,
        peer.plugged(vm, factory) as radio,
    ):
        try:
            run.menu(vm)
            initial = vm.drive_stats()
            run.label(vm, 404, 19, "BT OFF", run.AMBER)
            check(not radio.commands and not radio.interrupt, "Radio started before B")
            vm.press("a" if case == "split" else "b")
            active = case in ("split", "removed")
            run.label(
                vm,
                404,
                19,
                labels[case],
                run.CYAN if active else run.AMBER,
                timeout=30,
            )
            check(radio.advertising == active, "Unexpected advertising")
            if case == "split":
                check(
                    radio.loaded and radio.fragments and radio.ddc == blobs["BTAX.DDC"],
                    "Bad split event upload",
                )
                vm.press("b")
                run.label(vm, 404, 19, "BT OFF", run.AMBER)
            elif case == "removed":
                radio.unplugging = True
                vm.qmp.execute("device_del", id="peer")
                run.label(vm, 404, 19, "BT ERROR", run.AMBER, timeout=10)
            elif case == "no-firmware":
                check(
                    radio.commands == [0xFC05, 0xFC0D] and not radio.fragments,
                    "Unexpected download",
                )
            else:
                check(not radio.commands, "Unexpected radio command")
            run.next_step(vm, "Rest the pointer", "2")
            run.next_step(vm, "Move right")
            run.stroke(vm, "right")
            run.label(vm, 94, 171, "5 ")
            vm.press("r")
            run.menu(vm)
            report = record(vm, initial, image)
            report.update(
                label=labels[case],
                removed=case == "removed",
                fragments=radio.fragments,
                local_reports=5,
            )
            return report
        except BaseException:
            if dest:
                vm.save(dest / ("failure-" + case + ".png"))
            raise
