"""Start the POSITRON live shell on the current BLE boot."""

import argparse
import asyncio
import json
import os
import signal
import sys
import tempfile
import time
from pathlib import Path

from harness import x86_ble as ble
from harness.live.bridge import Bridge


def publish(path, record):
    if path:
        # Atomic metadata only. Never log commands, line contents, key or receipts.
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as f:
            print(json.dumps(record), file=f)
        os.replace(f.name, path)


async def main(args):
    with ble.key_session(args.key_file) as key:
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
        try:
            return await serve(args, key)
        finally:
            loop.remove_signal_handler(signal.SIGTERM)


async def serve(args, key):
    link = ble.Bluetooth(args.address)
    op = ble.Operator(link, key)
    last = None

    def progress(phase):
        nonlocal last
        if phase != last:
            print(phase, flush=True)
            last = phase
        stamp = time.time_ns()
        publish(args.status_file, dict(phase=phase, updated=stamp // 1_000_000_000, updated_ns=stamp,
                next=op.state.next if op.state else None, remote=bridge.commands,
                local_meter=bridge.local_meter, rules=len(bridge.workspace.rules) if bridge.workspace else 0,
                fast=op.fast, streaming=link.can_stream and link.stream,
                last_poll_ms=bridge.poll_ms, install_bytes_per_s=bridge.install_bytes_per_s,
                transport_retries=op.retries, last_service_ms=bridge.last, max_service_ms=bridge.longest))

    bridge = Bridge(op, progress)
    try:
        progress("connecting")
        await link.reconnect()
        if args.resume_waiting_at is not None:
            await bridge.resume(args.resume_waiting_at, wide=args.wide)
        else:
            await bridge.install(args.previous_sha256, args.replace_halted_at, wide=args.wide)
        await bridge.serve()
    except asyncio.CancelledError:
        # Let BlueZ release the link before another operator scans for it.
        progress("stopped")
        raise
    except (OSError, ValueError, EOFError):
        progress("stopped")
        # Transport exceptions and old command errors may include identifiers
        # or register contents. Keep them out of operator logs.
        print("Inspect the link and VM status before resuming.", file=sys.stderr)
        return 1
    finally:
        await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-file", required=True, type=Path)
    parser.add_argument("--status-file", type=Path, help="new private path for aggregate status only")
    parser.add_argument("--address")
    parser.add_argument("--wide", action="store_true", help="use the screen and span instructions")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replace-halted-at", type=int, metavar="NEXT")
    mode.add_argument("--resume-waiting-at", type=int, metavar="NEXT",
                      help="adopt the existing prompt and installed rules without reinstalling")
    parser.add_argument("--previous-sha256", help="verified digest of a disposable halted program")
    args = parser.parse_args()
    if (args.replace_halted_at is None) != (args.previous_sha256 is None):
        parser.error("Provide both NEXT and the prior program digest, or neither for a fresh boot")
    if args.status_file and args.status_file.exists():
        parser.error("Choose an unused status path")
    try:
        raise SystemExit(asyncio.run(main(args)))
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    except BlockingIOError:
        parser.exit(1, "Another controller holds this session.\n")
