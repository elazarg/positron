"""Boot the virtual USB once with an inert internal EFI program first in BootOrder."""

import argparse
import asyncio
import json
import time
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.boot_cycle import ovmf, stall
from bench.dev_cycle import guest as once
from bench.keep_file.local import runner
from bench.keep_file.local.trial import BOARD, open_editor, order, stats
from bench.keep_file.power import trial as end
from bench.keep_file.trial import digest
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, visible
from bench.portable_boot.guest import guest
from tools import x86_media

from . import build
from .probe import SYNC
from .restart import Power, begin
from .trial import PROMPT, reopen

LIMITED = "USB boot unverified    /    P  Power off    Esc  Cancel"
NVME = bytes.fromhex(
    "02010c00 d041030a 00000000 01010600 0002 03171000 01000000 0000000000000000 7fff0400"
)


def variables(vm, raw):
    selection = order(vm)
    options = ovmf.variables((vm.work / "vars.fd").read_bytes())
    first = selection["order"][0]
    check(
        selection["next"] is None
        and first not in (once.NUMBER, selection["usb"])
        and ovmf.device_path(options[f"Boot{first:04X}"]) == NVME
        and ovmf.device_path(options[f"Boot{once.NUMBER:04X}"])
        == once.device_path(raw),
        "Expected a consumed USB selection with NVMe first",
    )
    return {name: digest(data) for name, data in sorted(options.items())}


def marker(vm, signal):
    deadline = time.monotonic() + 40
    while (data := signal.read_bytes()) != stall.SIGNAL:
        check(stall.SIGNAL.startswith(data), "Unexpected internal marker")
        if time.monotonic() > deadline:
            raise TimeoutError("The inert internal loader did not start")
        time.sleep(0.05)
    stall.halted_pc(vm.qmp, timeout=3)
    return data


def refuse(app, vm, backend):
    disk = backend.disk
    index = len(disk.log)
    vm.press("f10")
    visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=LIMITED)
    vm.save(app.out / "power-only.png")
    vm.press("r")
    visible(vm, screen.EARLIER, "sunrise", cursor=3, checkpoint=SYNC)
    result = screen.counted(vm, backend, screen.EARLIER, "sunrise", "full")
    end.unchanged(vm, disk, index)
    return result


def exercise(app, raw, control, *, storage=fixture):
    with TemporaryDirectory() as tmp:
        loader = stall.inert_trial(Path(tmp))
    internal = x86_media.build(loader)
    seed = ovmf.selection(once.variables(raw), expected_path=once.device_path(raw))
    check(seed["next"] == seed["usb"] == once.NUMBER, "Missing USB selection")
    with storage(raw) as backend:
        disk = backend.disk
        with guest(
            raw,
            app.accel,
            1920,
            1080,
            keyboard="usb",
            board=BOARD,
            internal=internal,
            backend=backend,
            no_shutdown=True,
            allow_reset=True,
            usb_once=True,
        ) as vm:
            app.qemu = vm.qmp.greeting["QMP"]["version"]["qemu"]
            check(
                vm.qmp.execute("query-kvm")["enabled"] == (app.accel == "kvm"),
                "Accelerator",
            )
            signal = vm.work / "internal-entry"
            writer, boot = open_editor(app, vm, None, "once")
            original = variables(vm, raw)
            reads = stats(vm)[1]
            row = {
                "accelerator": app.accel,
                "original": digest(raw),
                "loader": digest(loader),
                "internal": digest(internal),
                "writer": writer,
                "seed": seed,
                "selection": boot,
                "initial_options": original,
                "initial_reads": reads,
            }
            durable = begin(app, vm, backend, raw, writer, "once", row)
            before = stats(vm)
            if not control:
                row["after_r"] = refuse(app, vm, backend)
            check(
                reads == stats(vm)[1]
                and not signal.read_bytes()
                and variables(vm, raw) == original,
                "Internal boot or changed selection before the power request",
            )
            row["power"] = Power(
                app, vm, backend, "restart" if control else "off"
            ).request(
                durable,
                screen.EARLIER,
                SYNC,
                "sunrise",
                3,
                prompt=PROMPT if control else LIMITED,
            )
            if control:
                marker(vm, signal)
            result = signal.read_bytes()
            writes, total = stats(vm)
            final = variables(vm, raw)
            check(
                result == (stall.SIGNAL if control else b"")
                and (total > reads if control else total == reads)
                and (vm.work / "internal.img").read_bytes() == internal,
                "Unexpected internal disk activity",
            )
            check(
                order(vm) == boot
                and final == original
                and writes == before[0]
                and vm.stick.read_bytes() == durable,
                "Boot choice or saved drive changed",
            )
            row.update(
                marker=result.decode(),
                internal_read_bytes=total,
                internal_write_or_discard_attempts=0,
                internal_identical=True,
                final_options=final,
                usb_write_bytes=writes,
                durable=digest(durable),
                bank=digest(durable[app.at : app.start]),
            )
            at = len(disk.log)
            stick = vm.stick
        end.detached(backend, at, stick, durable)
    row["cold"], final = reopen(app, durable, "once", storage=storage)
    check(final == durable, "Reopening wrote data")
    return row, final


def scenario(app, raw, control):
    print(app.accel, "one-time USB", "before" if control else "after", flush=True)
    row, final = exercise(app, raw, control)
    print(
        " ",
        row["power"]["event"],
        repr(row["marker"]),
        row["internal_read_bytes"],
        flush=True,
    )
    return [row], final, []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument(
        "--control", action="store_true", help="expect the reset at bee208de"
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    modes = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    data = asyncio.run(
        runner.run(
            args.out, modes, build.bundle, partial(scenario, control=args.control)
        )
    )
    data["control"] = args.control
    (args.out / "trial.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
