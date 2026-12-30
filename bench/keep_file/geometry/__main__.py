"""Save and reopen the notebook at the measured capacity and FAT cluster size."""

import argparse
import json
import secrets
from dataclasses import asdict
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.keep_file import reader
from bench.keep_file.active import build, destination, trial
from bench.keep_file.local import runner
from bench.keep_file.local.controls import no_menu
from bench.keep_file.local.trial import machine, menu, stats
from bench.keep_file.power import trial as power
from bench.keep_file.trial import Trial, digest
from bench.keep_media import witness as screen
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, visible
from bench.portable_boot import drivers
from bench.portable_boot.observe import DIM, Screen, wait
from harness.x86_boot import OVMF
from tools.boot_cycle import build as slots

from . import layout

TEXT_ONLY = "Draft missing    /    Unverified revision copied to RAM    /    No writes"


def mismatch(app, raw, case, storage):
    """Put each chooser on the other disk layout."""
    with storage(raw) as backend, machine(app, raw, backend) as (vm, row):
        wait(vm.capture, no_menu, "direct portable startup", 45)
        vm.no_writes(raw)
        row.update(case=case, portable_map=True, disk_bytes=backend.disk.size)
    return row


def damage(app, saved, case):
    """Inject damage into a copy after a successful sync, independently of power loss."""
    note = app.notebook(saved)
    revision = screen.REVISION * screen.BLOCK
    intact = note[revision : revision + screen.LENGTH]
    original = reader.decode(intact, screen.REVISION, app.identity)
    check(original and original.confirmed == "sun", "Missing confirmed text")
    cluster = case != "sector"
    if cluster:
        start, length = layout.CLUSTER, layout.CLUSTER
        text, state, hint = "", screen.INVALID, "Local editing available"
        if case == "cluster":
            text, state = "sun", TEXT_ONLY
    else:
        start = screen.SECOND * screen.BLOCK + screen.PREFIX
        length = screen.BLOCK
        text, state, hint = (
            "sun",
            screen.SURVIVED,
            "Incomplete history    /    Read only",
        )
    at = app.start + start
    raw = saved[:at] + bytes(length) + saved[at + length :]
    # These controls each differ by one byte from the otherwise salvageable file.
    fault = {"residue": start, "digest": revision + screen.LENGTH - 1}.get(case)
    if fault is not None:
        pos = app.start + fault
        raw = raw[:pos] + bytes([raw[pos] ^ 1]) + raw[pos + 1 :]
    damaged = app.notebook(raw)
    decoded = reader.decode(
        damaged[revision : revision + screen.LENGTH], screen.REVISION, app.identity
    )
    check(
        note != damaged and decoded == (None if case == "digest" else original),
        "Unexpected revision after damage",
    )
    lone = reader.lone_revision(damaged, app.identity, app.binding)
    check(
        lone == (original if case == "cluster" else None),
        "Unexpected text-only recovery",
    )
    if cluster:
        try:
            reader.recover(damaged, app.identity, app.binding)
        except ValueError as error:
            check(str(error) == "No complete checkpoint", "Unexpected reader failure")
        else:
            raise ValueError("Opened two missing checkpoints")
    else:
        result = reader.recover(damaged, app.identity, app.binding)
        check(result.fallback and result.checkpoint.draft == text, "Wrong fallback")
    with layout.storage(raw) as backend, machine(app, raw, backend) as (vm, row):
        wait(vm.capture, menu, "notebook menu", 45)
        vm.press("n")
        origin = original.writer if text else None
        boot = visible(
            vm,
            state,
            text,
            checkpoint=hint,
            cursor=len(text),
            origin=origin,
            timeout=35,
        )
        check(boot != original.writer, "Repeated boot identity")
        view = Screen(vm.capture())
        banner = view.says(164, 57, "CONFIRMED", DIM)
        check(
            banner == (not cluster) and view.says(426, 16, "0 " if cluster else "1 "),
            "Wrong confirmation or checkpoint number",
        )
        vm.save(app.out / f"{case}.png")
        before = stats(vm)
        index = len(backend.disk.log)
        vm.press("f2", "f3", "f4", "f5", "f10")
        visible(vm, state, text, checkpoint=power.NO_SAVE)
        vm.press("r", "x", "f2", "f3", "f4", "f5", "f10")
        edited = text + "x"
        status = state if cluster else screen.RECOVERED
        visible(vm, status, edited, checkpoint=power.DIRTY)
        vm.press("p")
        visible(vm, status, edited, checkpoint=hint, cursor=len(edited))
        checked = screen.counted(vm, backend, status, edited, "full")
        if lone:
            vm.save(app.out / "typing.png")
        power.unchanged(vm, backend.disk, index)
        vm.no_writes(raw)
        check(stats(vm) == before, "Disk activity on refused save")
        row.update(
            case=case,
            source=digest(saved),
            boot=boot,
            offset=start,
            length=length,
            flip=fault,
            revision=asdict(decoded) if decoded else None,
            origin=origin,
            cursor=len(text),
            confirmed_banner=banner,
            after_open_operations=len(backend.disk.log) - index,
            power_prompts=[power.NO_SAVE, power.DIRTY],
            file=digest(damaged),
            opened=text,
            state=state,
            typed=edited,
            counted=checked,
        )
    return row


def scenario(app, raw):
    rows, controls = [], []
    for case in ("cut", "before", "after", "once"):
        print(app.accel, case, flush=True)
        visits = []
        storage = partial(layout.storage, visits=visits)
        if case == "once":
            row, _ = destination.exercise(app, raw, False, storage=storage)
            row["case"] = case
        else:
            row, disk = trial.cut(app, raw, case, storage=storage)
            row["cold"], _ = trial.reopen(app, disk, case, storage=storage)
            check(row["survived"] == row["cold"]["opened"], "Wrong notebook after cut")
            if case == "cut":
                for fault in ("sector", "cluster", "residue", "digest"):
                    print(app.accel, fault, flush=True)
                    controls.append(damage(app, disk, fault))
        cold = row["cold"]
        check(
            row["durable"] == cold["original"] and len(visits) == 2,
            "Wrong disk at restart",
        )
        print(" ", cold["opened"]["checkpoint"], visits, flush=True)
        rows.append(dict(row, visits=visits))
    return rows, controls


def run(out, modes):
    identity = secrets.token_bytes(16)
    runs, controls = [], []
    with TemporaryDirectory() as tmp:
        key = Path(tmp) / "guest.pem"
        images, kit = drivers.synthetic(key)
        standard, _, small, small_meta = runner.prepare(kit, identity, build.bundle)
        compact, _, large, meta = runner.prepare(
            kit, identity, partial(build.bundle, large=True)
        )
        check(
            small != large
            and meta["editor"] == small_meta["editor"]
            and meta["bank"] == small_meta["bank"],
            "Expected different choosers with identical editor and bank",
        )
        raw, at = layout.expand(compact)
        other, second_at = layout.expand(standard)
        check(
            at == second_at and digest(raw[at : at + slots.FILE_SIZE]) == meta["bank"],
            "Slot file moved or changed",
        )
        for accel in modes:
            folder = out / accel
            folder.mkdir()
            app = Trial(
                accel,
                key,
                kit,
                images[2],
                large,
                identity,
                at,
                folder,
                entry=layout.ENTRY,
            )
            rows, extra = scenario(app, raw)
            runs.extend(rows)
            controls.extend(extra)
            print(accel, "mismatched choosers", flush=True)
            controls.append(mismatch(app, compact, "large-on-small", fixture))
            controls.append(mismatch(app, other, "small-on-large", layout.storage))
    return {
        "build": meta,
        "small": small_meta,
        "qemu": app.qemu,
        "ovmf": {
            name: digest((OVMF / f"OVMF_{name}_4M.fd").read_bytes())
            for name in ("CODE", "VARS")
        },
        "geometry": layout.dimensions(raw),
        "binding": app.binding.hex(),
        "update_offset": at,
        "runs": runs,
        "controls": controls,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    modes = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    report = run(args.out, modes)
    (args.out / "trial.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
