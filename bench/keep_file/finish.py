"""Test explicit synchronization from the native owner after leaving the editor."""

import argparse
import asyncio
import json
import secrets
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.boot_cycle import rehearse as boot
from bench.dev_cycle import dwell, rehearse
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, visible
from bench.keep_radio.trial import consumed
from bench.portable_boot import drivers
from harness.x86_boot import OVMF

from . import build, flush, reader
from .trial import (
    EXIT,
    Trial,
    audit,
    digest,
    edit,
    first_save,
    order,
    traffic,
)

CASES = ("ordinary", "sync", "error", "pending")


async def finish(app, raw, case):
    pending = case == "pending"
    with fixture(raw) as backend:
        disk = backend.disk
        with app.machine(raw, backend=backend) as env, rehearse.live_radio(env[0]):
            radio, capture, vm, stick, row = env
            if pending:
                radio.native = True
                live = raw
                prior = None
                label = None
            else:
                label = visible(vm, screen.AVAIL, timeout=45)
                prior = order(radio, raw)
                opened = disk.read(0, len(raw))
                consumed(raw, opened, app.at)
                before = boot.stats(radio)[1]
                edit(vm, None)
                check(
                    boot.stats(radio)[1] == before, "Internal disk read while editing"
                )
                live = disk.read(0, len(raw))
                audit(opened, live, app.start, first_save(app.notebook(raw), label))
                vm.press("esc")
                visible(vm, screen.EARLIER, "sunrise", checkpoint=EXIT)
                vm.press("d")
                radio.native = True
            op = await rehearse.dashboard(radio, capture)
            if prior is None:
                prior = order(radio, raw)
            check(
                order(radio, raw) == prior and prior["next"] is None,
                "Unexpected boot order",
            )
            check(disk.read(0, len(raw)) == live, "Unexpected change on return")
            before = boot.stats(radio)
            checkpoint = len(disk.log)
            result = meta = None
            if case != "ordinary":
                if case == "error":
                    disk.arm([{"op": "flush", "action": "error", "index": 0}])
                result, meta = await flush.finish(op, app.key)
                check(result["released"], "Device still claimed")
            check(
                boot.stats(radio) == before,
                "New write or internal read while finishing",
            )
            check(order(radio, raw) == prior, "Changed boot order")
            check(
                disk.read(0, len(raw)) == live, "Logical disk changed while finishing"
            )
            change = len(disk.log)
            lost = disk.lose_cache()
            durable = stick.read_bytes()
        check(backend.wait_disconnected(8), "USB server still in use")
        check(stick.read_bytes() == durable, "Changed after losing power")
        ops = [
            r for r in disk.log[checkpoint:change] if r["event"] in ("write", "flush")
        ]
        check(all(r["event"] == "flush" for r in ops), "Service wrote a block")
        effects = [r["result"] for r in ops]
        check(
            not any(r["event"] == "write" for r in disk.log[change:]), "Write after cut"
        )
        row.update(
            case=case,
            writer=label,
            prior_io=traffic(disk.log[:checkpoint]),
            dashboard=meta,
            result=result,
            flush_replies=effects,
            lost_bytes=lost["bytes"],
            lost_writes=lost["writes"],
            live=digest(live),
            durable=digest(durable),
            final_file=digest(app.notebook(durable)),
            cold=asdict(
                reader.recover(app.notebook(durable), app.identity, app.binding)
            ),
            a_nonempty=any(durable[app.at + 512 : app.at + 1024]),
            service_writes=0,
            service_internal_reads=0,
            order_unchanged=True,
        )
        check(durable in (raw, live), "Partial USB image")
        if case == "sync":
            check(
                effects == ["ok"]
                and list(result.values()) == [0, 1, 1, 1, 1]
                and durable == live
                and not lost["bytes"],
                "No device synchronization",
            )
        if case == "pending":
            check(
                not effects
                and list(result.values()) == [39, 0, 0, 0, 1]
                and durable == raw,
                "Nonempty A was accepted",
            )
        if case == "error":
            check(
                effects == ["error injected, not applied"]
                and result["fault"]
                and not result["synchronized"],
                "Synchronization error lost",
            )
    return row, durable


async def cold_boot(app, raw):
    with app.machine(raw) as env:
        radio, capture, _, stick, row = env
        op = await rehearse.dashboard(radio, capture)
        check(
            stick.read_bytes() == raw and not boot.stats(radio)[0],
            "New cold boot changed the disk",
        )
        check(order(radio, raw)["next"] is None and op, "Unexpected boot state")
        row.update(dashboard=True)
    return row


async def run(out, accelerators):
    identity = secrets.token_bytes(16)
    image, manifest = build.bundle(identity)
    rows = []
    with TemporaryDirectory() as tmp:
        key = Path(tmp) / "guest.pem"
        images, kit = drivers.synthetic(key)
        binding = sha256(kit[1][:512]).digest()
        blank = build.empty(identity, binding)
        raw, at, _, _ = dwell.one_shot(key, kit, image, notebook=blank)
        for accel in accelerators:
            app = Trial(accel, key, kit, images[2], image, identity, at, out)
            for case in CASES:
                disk = raw
                if case == "pending":
                    # The clean fixture still has an older signed A behind B.
                    disk = raw[:at] + kit[1] + raw[at + len(kit[1]) :]
                print(accel, case, flush=True)
                row, durable = await finish(app, disk, case)
                row["accelerator"] = accel
                print(" ", row["lost_bytes"], row["result"], flush=True)
                if case == "sync":
                    row["restart"] = await cold_boot(app, durable)
                rows.append(row)
    return {
        "build": manifest,
        "ovmf": {
            name: digest((OVMF / f"OVMF_{name}_4M.fd").read_bytes())
            for name in ("CODE", "VARS")
        },
        "binding": binding.hex(),
        "qemu": app.qemu,
        "update_offset": at,
        "runs": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    accels = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    data = asyncio.run(run(args.out, accels))
    (args.out / "trial.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
