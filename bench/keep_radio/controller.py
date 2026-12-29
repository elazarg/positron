"""Opt-in physical study. Start one signed trial or attach one test folder."""

import argparse
import asyncio
import json
import os
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.boot_cycle import physical
from bench.dev_cycle import controller
from bench.input_lab.wire import check
from bench.input_radio.monitor import Radio
from bench.input_radio.provision import controller_key, default_key
from bench.portable_keep.service import UNAVAILABLE
from bench.readback import linux, workshop
from bench.readback.revision import CheckedFolder
from tools.boot_cycle import release

from . import build, verify
from .protocol import Connection, Service

GUIDANCE = {
    "idle": "Check the folder name here. F2 selects it on the Predator.",
    "selected": "F3 confirms the test word sun. F2 cancels.",
    "queued": "Checking the selected folder.",
    "sent": "The write may have arrived. Waiting for a fresh read.",
    "reading": "Checking revision 1.",
    "uncertain": "Result unknown. Keep this process running. F5 requests a fresh check.",
    "folder changed": "Restore the original folder. F5 checks again.",
    "folder unavailable": "Cannot inspect the folder. Keep the draft open. F5 checks again.",
    "different": "Conflict. No further writes.",
    "verified": "The editor verified revision 1. Later edits remain in RAM.",
}


def announce(message):
    print(GUIDANCE.get(message, message), flush=True)


async def disconnect(link, notify):
    """A failed close says nothing about the file or the pending decision."""
    try:
        await link.close()
    except (OSError, EOFError):
        notify("Bluetooth disconnect unconfirmed.")
        return False
    return True


async def follow(
    link, key, image, service, *, offline=0, reconnects=None, notify=announce
):
    """Retain the same service, including its single write attempt, across outages."""
    channel = previous = None
    checked = False
    unavailable = False
    try:
        while True:
            try:
                if channel is None:
                    await link.reconnect()
                    channel = await Connection.open(link, key, image)
                    notify("Connected to the signed workspace")
                row = await channel.poll()
                if row.length:
                    request = await channel.request(row, service)
                    if request and request.op == b"W":
                        check(
                            request.data == b"sun",
                            "This study only accepts the test word sun",
                        )
                    reply = service.respond(row, request)
                    if offline and reply.op == b"A":
                        # The editor has handed out W. Withhold the receipt
                        # and keep the original folder open throughout the pause.
                        channel = None
                        if await disconnect(link, notify):
                            notify("Offline after publication")
                        else:
                            notify("Pausing requests after publication.")
                        await asyncio.sleep(offline)
                        offline = 0
                        continue
                    if reply.op == b"D":
                        checked = reply.data == b"sun"
                    row = await channel.answer(row, reply, service)
                    if request and request.op in (b"H", b"Q"):
                        unavailable = reply == UNAVAILABLE
                state = "folder changed" if row.changed else row.state
                if unavailable and not row.changed and not row.length:
                    state = "folder unavailable"
                if state == "verified":
                    check(
                        service.attempted and checked and service.current(),
                        "No matching check on this attachment",
                    )
                if state != previous:
                    notify(state)
                    previous = state
                if state in ("verified", "different"):
                    return state
                if not row.length:
                    await asyncio.sleep(0.25)
            except (OSError, EOFError):
                # The live service owns the selected folder and the only
                # publication attempt. Only tests limit link retries.
                if reconnects == 0:
                    raise
                if reconnects is not None:
                    reconnects -= 1
                channel = None
                notify("Link interrupted. Checking the trial again.")
                await asyncio.sleep(1)
    finally:
        await disconnect(link, notify)


async def start(backup, image):
    controller.installation(backup)
    current = release.checked(release.TARGET)
    report = {}
    async with physical.predator() as op:
        await controller.start(
            op,
            current,
            image,
            report,
            title="Preparing copy trial",
            next_step="Wait for the scratchpad",
        )
    check(report["restart_acknowledged"], "Unconfirmed restart")
    announce("Restart acknowledged. Wait for the scratchpad before starting the radio.")


async def serve(path, image, offline):
    check(
        path.is_dir() and not path.is_symlink(), "Choose an existing empty test folder"
    )
    key = controller_key(default_key())
    with TemporaryDirectory() as tmp, workshop.workshop(Path(tmp)) as (fresh, _):
        binary = linux.alignment(Path(tmp))
        with closing(CheckedFolder(path, fresh, binary)) as folder:
            check(not os.listdir(folder.fd), "Choose a new empty test folder")
            announce(f"ThinkPad folder    {folder.path}")
            announce(
                "Keep this process running across outages. Ctrl-C ends this attachment."
            )
            announce(
                "Unencrypted test. Type sun only. F6 starts the radio. F2 selects. F3 confirms."
            )
            if offline:
                announce(
                    f"After publication, requesting disconnect and pausing for {offline} seconds."
                )
            state = await follow(
                Radio(None), key, image, Service(folder), offline=offline
            )
            if state != "verified":
                raise SystemExit(
                    "The workspace reported a conflict. Inspect the test folder."
                )
            if not verify.reopen(folder):
                raise SystemExit(
                    "The editor verified an earlier read. A separate process could "
                    "not confirm the copy now. Keep the draft open and inspect the folder."
                )
            announce(
                "A separate process found only revision 1, containing sun, in the selected folder."
            )
            announce("Check the draft and the verification message on the Predator.")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    launch = commands.add_parser(
        "start", help="Write the inactive slot and restart the paired Predator once"
    )
    launch.add_argument("--backup", type=Path, required=True)
    listen = commands.add_parser(
        "serve", help="Serve one test revision on the paired ThinkPad"
    )
    listen.add_argument("--keep-in", type=Path, required=True)
    listen.add_argument("--offline-for", type=int, default=0, metavar="SECONDS")
    args = parser.parse_args()
    if args.command == "serve" and args.offline_for < 0:
        parser.error("Choose a nonnegative offline duration")
    image, _ = build.bundle()
    announce(json.dumps(controller.expected(image)))
    if args.command == "start":
        await start(args.backup, image)
    else:
        await serve(args.keep_in, image, args.offline_for)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
