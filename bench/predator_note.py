"""Run the notebook on the USB guest, check the Predator or conduct the local keyboard trial."""

import argparse
import asyncio
import json
import sys
import tempfile
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path

from bench import note_witness, touch_startup, x86_note
from bench.operator import note_target as target
from bench.operator.note_folder import ObservedFolder
from bench.x86_ble import check
from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import render, revisions
from harness.cockpit.revisions import Phase, RevisionPeer, Step

SAMPLE = b"sun"
SECONDS = 62


@asynccontextmanager
async def predator():
    """Only the already provisioned lab receiver. Keep boot material in memory."""
    link = ble.Bluetooth(None)
    try:
        await link.reconnect()
        yield await ble.provisioned_operator(link, ble.audio_path().read_bytes())
    finally:
        await link.close()


class Link:
    """Same operator session across both cuts. Recheck the running program."""

    def __init__(self, op, build, guest):
        self.op = op
        self.build = build
        self.guest = guest
        self.reconnects = 0

    async def down(self):
        if self.guest:
            self.guest[0].disconnect()
        else:
            await self.op.transport.close()

    async def up(self):
        if self.guest:
            self.op.transport.connect()
        else:
            await self.op.transport.reconnect()
        await target.version(self.op, self.build["generation"], self.build["sha256"])
        self.reconnects += 1

    def during_put(self):
        # Folder.put runs outside the Bluetooth loop. Do not complete the
        # directory sync until the controller has confirmed disconnection.
        loop = asyncio.get_running_loop()

        def disconnect():
            asyncio.run_coroutine_threadsafe(self.down(), loop).result(timeout=25)

        return disconnect


async def offline(link, seconds):
    await link.down()
    start = time.monotonic()
    if link.guest:
        _, capture, press = link.guest
        press("2")
        press("n")
        for key in ("s", "u", "n", "tab"):
            press(key)
        await asyncio.sleep(1)
        await note_witness.observe(capture, "sun", 0, "COPY REQUESTED", "WAIT FOR PEER")
        for key in ("r", "i", "s", "e", "grave_accent"):
            press(key)
        await note_witness.observe(
            capture, "sunrise", 1, "COPY REQUESTED", "WAIT FOR PEER"
        )
    else:
        print(
            "OFFLINE. Press 2 then N. Type sun, press Tab, type rise and press the key below Esc once. Leave the note open.",
            file=sys.stderr,
            flush=True,
        )
    await asyncio.sleep(max(0, seconds - (time.monotonic() - start)))
    elapsed = round((time.monotonic() - start) * 1000)
    if link.guest:
        check(link.guest[0].advertising, "Unexpected guest connection")
    await link.up()
    return elapsed


async def exercise(op, key, folder, *, guest=None, seconds=SECONDS):
    physical = guest is None
    before, build = await target.install(op, key, physical=physical)
    service = RevisionPeer(folder)
    link = Link(op, build, guest)
    initial = await service.attach(op)
    check(initial.phase == Phase.IDLE, "Expected an empty notebook")
    elapsed = await offline(link, seconds)
    pending = await revisions.status(op)
    check(pending.step == Step.WAIT, "Reconnected without a fresh folder offer")
    check(pending.phase == Phase.WAITING, "No Keep request during the offline minute")
    info = await x86_note.metrics(op)
    pin = (await render.focus(op))["pin"]
    before_claim = await service.attach(op)
    check(
        before_claim.revision == 1 and before_claim.step == Step.APPEND,
        "Expected the first slot",
    )
    folder.disconnect = link.during_put()
    check(
        await service.serve(op, before_claim) == Step.APPEND and folder.cut,
        "No publication cut",
    )
    if guest:
        await note_witness.observe(
            guest[1], "sunrise", 1, "OUTCOME UNKNOWN", "CHECK REVISION"
        )
    await asyncio.sleep(1.5)
    await link.up()
    issued = await revisions.status(op)
    check(
        issued.phase == Phase.SENT and issued.step == Step.WAIT,
        "Missing unresolved attempt",
    )
    probe = await service.attach(op)
    check(
        probe.step == Step.CHECK and probe.revision == 1,
        "Expected a check of the original slot",
    )
    check(await service.serve(op, probe) == Step.CHECK, "Readback unavailable")
    finished = await revisions.status(op)
    check(
        finished.phase == Phase.VERIFIED and finished.revision == 1, "Readback differs"
    )
    if guest:
        await note_witness.observe(
            guest[1], "sunrise", 1, "COPY VERIFIED", "EDITS UNSAVED"
        )
    return {
        "platform": "predator" if physical else "qemu",
        "authority": "ThinkPad lab" if physical else "disposable QEMU",
        "before": before,
        "build": build,
        "offline_ms": elapsed,
        "reconnects": link.reconnects,
        "edits": info["edits"],
        "samples": info["samples"],
        "offline_epoch_changes": pending.epoch - initial.epoch,
        "pin": pin,
        "cut_before_directory_sync": folder.cut,
        "writes": folder.puts,
        "reads": folder.reads,
        "revision": finished.revision,
        "retries": op.retries,
        "keyboard": await render.keyboard(op),
        "screen": "unobserved" if physical else "QMP pixels",
    }


async def run(tmp, accel=None, *, seconds=SECONDS):
    path = tmp / "trial"
    with closing(ObservedFolder(path)) as folder:
        if accel:
            async with touch_startup.dashboard(tmp, accel, preload=True) as (
                radio,
                op,
                capture,
                press,
            ):
                result = await exercise(
                    op,
                    tmp / "test.pem",
                    folder,
                    guest=(radio, capture, press),
                    seconds=seconds,
                )
                result["accelerator"] = accel
        else:
            async with predator() as op:
                result = await exercise(op, touch.key_path(), folder)
    files = list(path.iterdir())
    result["sample_reopened"] = (
        files == [path / "positron-00000001.txt"] and files[0].read_bytes() == SAMPLE
    )
    return result


def passed(row):
    return (
        row["offline_ms"] >= 60_000
        and row["reconnects"] == 2
        and row["edits"] == 7
        and row["pin"] == 2
        and row["offline_epoch_changes"] == 3
        and row["cut_before_directory_sync"]
        and row["sample_reopened"]
        and row["writes"] == row["reads"] == [1]
        and row["revision"] == 1
        and row["keyboard"] == "notebook"
    )


async def check_predator():
    async with predator() as op:
        before, _ = await target.ready(op, physical=True)
        return before


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--accel", choices=("kvm", "tcg"))
    choice.add_argument(
        "--check-predator", action="store_true", help="Read status only"
    )
    choice.add_argument(
        "--predator",
        action="store_true",
        help="Load generation 15 in RAM until reboot. Requires a local typist.",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.check_predator:
        result = asyncio.run(check_predator())
    else:
        with tempfile.TemporaryDirectory() as tmp:
            result = asyncio.run(run(Path(tmp), args.accel))
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")
    if not args.check_predator and not passed(result):
        raise SystemExit("The keyboard and copy checks did not all pass")


if __name__ == "__main__":
    main()
