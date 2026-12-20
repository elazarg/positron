"""Witness a halted trial and forced recovery using only disposable guests."""

import argparse
import asyncio
import json
import re
import select
import subprocess
import tempfile
import time
from pathlib import Path

from bench import touch_startup
from bench.boot_cycle import media, operator, ovmf, rehearse
from bench.x86_ble import check
from harness.x86_boot import OVMF
from tools import build_x86, live_x86, x86_ble_kit, x86_media
from tools.boot_cycle import build, release

SOURCE = Path(__file__).resolve().with_name("stall.c")
SIGNAL = b"STALL\n"


def inert_trial(work):
    subprocess.run(
        [build_x86.compiler(), *build_x86.FLAGS, "-c", SOURCE, "-o", "stall.obj"],
        cwd=work,
        check=True,
    )
    subprocess.run(
        [
            *build_x86.linker(),
            "/subsystem:efi_application",
            "/entry:efi_main",
            "/nodefaultlib",
            "/machine:x64",
            "/timestamp:0",
            "/out:stall.efi",
            "stall.obj",
        ],
        cwd=work,
        check=True,
    )
    trial = (work / "stall.efi").read_bytes()
    x86_media._check_loader(trial)
    return trial


def wait_for_trial(radio):
    """Keep servicing the synthetic USB controller until the test port fires."""
    deadline = time.monotonic() + 60
    while (signal := radio.trial_signal.read_bytes()) != SIGNAL:
        check(SIGNAL.startswith(signal), "Unexpected trial signal")
        if time.monotonic() > deadline:
            raise TimeoutError("The trial did not start")
        if select.select([radio.sock], [], [], 0.05)[0]:
            radio.sock.settimeout(4)
            radio.handle()


def halted_pc(monitor, timeout=0):
    # Debug output can reach the host just before the CPU executes HLT.
    deadline = time.monotonic() + timeout
    while True:
        registers = monitor.execute(
            "human-monitor-command", **{"command-line": "info registers"}
        )
        pc = re.search(r"\bRIP=([0-9a-fA-F]+)", registers)
        if pc and "HLT=1" in registers:
            return pc[1]
        if time.monotonic() >= deadline:
            raise TimeoutError("Trial CPU did not halt")
        time.sleep(0.01)


def resets(monitor):
    monitor.execute("query-status")
    return [
        row["data"]["reason"] for row in monitor.events() if row["event"] == "RESET"
    ]


async def dashboard(radio, capture):
    radio.wait(lambda: radio.advertising, 60)
    await asyncio.sleep(0.75)
    rehearse.check_label(capture())
    return await touch_startup.connect(radio, release.TARGET)


async def exercise(accel, key, base, confirmed, trial, files):
    public = live_x86.public(key)
    seal = build.marker(public, bytes(range(32)))
    selector = build.selector(base, public, seal)
    arena = bytearray(build.blank(seal))
    record = build.record(key, confirmed, 1, 0, build.KEEP)
    arena[512 : 512 + len(record)] = record
    pos = build.payload(0)
    arena[pos : pos + len(confirmed)] = confirmed
    raw, start = media.image(selector, base, public, arena, files=files)

    with media.guest(accel, raw, revision=16, files=files, witness=True) as vm:
        radio, capture, _, usb, internal = vm
        monitor = radio.monitor
        original = internal.read_bytes()
        op = await dashboard(radio, capture)
        before = ovmf.selection(radio.variables.read_bytes())
        check(before["next"] is None, "BootNext already in use")
        resets(monitor)
        async with operator.maintenance(op, key) as job:
            receipt = await job.publish(confirmed, trial)
            staged = usb.read_bytes()[start : start + build.FILE_SIZE]
            rehearse.verify_record(staged, confirmed, key, 1, 0, build.KEEP)
            rehearse.verify_record(staged, trial, key, 2, 1, build.TRIAL)
            await job.select()
            selected = ovmf.selection(radio.variables.read_bytes())
            check(selected == (before | {"next": before["usb"]}), "Wrong BootNext")
            await job.reboot()
        wait_for_trial(radio)
        history = resets(monitor)
        check(history == ["guest-reset"], "Missing guest reset")
        pc = halted_pc(monitor, timeout=2)
        halted = time.monotonic()
        await asyncio.sleep(0.5)
        check(halted_pc(monitor) == pc, "Trial resumed unexpectedly")
        elapsed = int(1000 * (time.monotonic() - halted))
        after = ovmf.selection(radio.variables.read_bytes())
        check(after == before, "BootNext survived")
        consumed = staged[:1024] + bytes(512) + staged[1536:]
        check(
            usb.read_bytes()[start : start + build.FILE_SIZE] == consumed,
            "Trial was not consumed before the stall",
        )

        # The trial cannot initiate this reset. Keep the same guest pflash,
        # USB image and controller. Never invoke a host firmware interface.
        monitor.execute("system_reset")
        op = await dashboard(radio, capture)
        history += resets(monitor)
        check(
            history == ["guest-reset", "host-qmp-system-reset"],
            "Unexpected rescue reset",
        )
        async with operator.maintenance(op, key) as job:
            state = await job.status()
            check(
                (state["slot"], state["kind"], state["sequence"]) == (0, build.KEEP, 1)
                and state["sha256"] == build.digest(confirmed).hex(),
                "The confirmed image did not return",
            )
        final = ovmf.selection(radio.variables.read_bytes())
        check(final == before, "Boot order changed")
        signal = radio.trial_signal.read_bytes()
        check(signal == SIGNAL, "Trial ran more than once")
        check(
            usb.read_bytes()[start : start + build.FILE_SIZE] == consumed,
            "Recovery changed the arena",
        )
        rehearse.stats(radio)
        check(original == internal.read_bytes(), "Virtual NVMe changed")
        return {
            "accelerator": accel,
            "qemu": monitor.greeting["QMP"]["version"]["qemu"],
            "ovmf_sha256": build.digest((OVMF / "OVMF_CODE_4M.fd").read_bytes()).hex(),
            "trial_source_sha256": build.digest(SOURCE.read_bytes()).hex(),
            "trial_sha256": build.digest(trial).hex(),
            "trial_slot": receipt["target"],
            "trial_sequence": receipt["incoming"],
            "trial_bytes": receipt["done"],
            "boot_order": before["order"],
            "usb_entry": before["usb"],
            "boot_next": [
                snapshot["next"] for snapshot in (before, selected, after, final)
            ],
            "resets": history,
            "trial_entries": signal.count(SIGNAL),
            "same_halted_pc_ms": elapsed,
            "only_trial_record_cleared_in_arena": True,
            "returned": {
                "version": release.version(release.TARGET),
                "slot": state["slot"],
                "sequence": state["sequence"],
                "kind": state["kind"],
            },
            "nvme_write_or_discard_attempts": 0,
            "nvme_identical": True,
        }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    selected = parser.parse_args().accel
    modes = ("kvm", "tcg") if selected == "both" else (selected,)
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        key = work / "guest.pem"
        live_x86.generate(key)
        base, _ = build.desktop(key, release.BASE)
        confirmed, _ = build.desktop(key, release.TARGET)
        trial = inert_trial(work)
        files = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
        results = [
            await exercise(accel, key, base, confirmed, trial, files) for accel in modes
        ]
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
