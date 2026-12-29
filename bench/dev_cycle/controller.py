"""Use the paired dashboard to launch one input trial on the dedicated SanDisk."""

import asyncio
import json
import sys
import time
from contextlib import asynccontextmanager

from bench import wifi_board
from bench.boot_cycle import operator, physical
from bench.input_lab import volume
from bench.input_lab.wire import Frame, check
from bench.input_radio.monitor import Radio
from bench.input_radio.protocol import Monitor
from bench.input_radio.provision import controller_key, default_key
from harness import x86_touch
from harness.cockpit import render
from tools.boot_cycle import build as slots
from tools.boot_cycle import release

from . import build, medium, protocol


def expected(image):
    return {
        "sequence": 3,
        "slot": 0,
        "kind": slots.TRIAL,
        "length": len(image),
        "sha256": slots.digest(image).hex(),
    }


def installation(backup):
    # The running v0.13.4 also exists in ordinary kits without a development
    # entry. Verify our local installation record before requesting a trial.
    record, wanted, _, manifest = medium.prepared(backup.resolve(strict=True))
    check(
        "pending" not in record and record["study"] == volume.summary(wanted),
        "Expected a complete paired development installation",
    )
    return manifest["sha256"]


def validate(state, current, *, returned=False):
    physical.validate(state, current, None, True)
    check(
        (state["slot"], state["sequence"], state["kind"]) == (1, 2, slots.KEEP)
        and (state["seq_b"], state["kind_b"]) == (2, slots.KEEP)
        and not state["selected"]
        and state["length"] == len(current),
        "Need the confirmed B slot and no pending boot",
    )
    allowed = {(0, 0)}
    if not returned:
        allowed.add((1, slots.KEEP))
    check(
        (state["seq_a"], state["kind_a"]) in allowed, "Unconsumed or unexpected A slot"
    )


async def check_dashboard(op):
    prior = await wifi_board.ready(op)
    check(
        prior["receiver"] == release.TARGET and prior["generation"] == 13,
        "Expected the paired v0.13.4 dashboard",
    )
    check(await render.keyboard(op) == "dashboard", "Local typing in progress")


async def inspect(op, *, returned=False):
    await check_dashboard(op)
    current = release.checked(release.TARGET)
    async with operator.maintenance(op, x86_touch.key_path(), development=True) as job:
        state = await job.status()
        validate(state, current, returned=returned)
        result = {
            "version": release.version(release.TARGET),
            "boot": state,
            "service": job.meta,
        }
    result["retries"] = op.retries
    return result


async def start(
    op,
    current,
    image,
    report,
    *,
    title="Preparing input trial",
    next_step="Wait for the input lab",
):
    await check_dashboard(op)
    await physical.message(
        op,
        title,
        "The wired mouse pauses briefly",
        "Keep the SanDisk connected",
    )
    try:
        async with operator.maintenance(
            op, x86_touch.key_path(), development=True
        ) as job:
            state = await job.status()
            validate(state, current)
            report.update(service=job.meta, boot=state)
            report["receipt"] = await physical.publish(op, job, current, image, False)
            await physical.restart(op, job, report, 15, next_step=next_step)
    except Exception as error:
        if op.state is not None and not report.get("restart_acknowledged"):
            try:
                if await render.keyboard(op) == "dashboard":
                    await physical.message(
                        op,
                        "Trial launch stopped",
                        "Check the result on the ThinkPad",
                        "Leave the SanDisk connected",
                    )
            except (OSError, ValueError, RuntimeError, EOFError):
                error.add_note("Could not update the local dashboard")
        raise
    report["retries"] = op.retries


@asynccontextmanager
async def observe(timeout=60, *, match=None):
    # Reconnect for discovery, authentication or observation only. Keep
    # the caller's action outside the retry block even if its reply is lost.
    root = controller_key(default_key())
    deadline = time.monotonic() + timeout
    link = Radio(None)
    try:
        while True:
            try:
                await link.reconnect()
                monitor = await Monitor.open(link, root)
                receipt = await trial(monitor, match)
                break
            except (OSError, EOFError):
                if time.monotonic() >= deadline:
                    raise
                print(
                    "Link interrupted. Reconnecting for a fresh status.",
                    file=sys.stderr,
                    flush=True,
                )
                await asyncio.sleep(1)
        yield monitor, receipt
    finally:
        await link.close()


async def trial(monitor, match=None):
    receipt = await protocol.identify(monitor, match)
    frame = Frame.read(await monitor.read())
    check(
        (receipt.session, receipt.cue) == (frame.session, frame.cue),
        "Trial changed during status read",
    )
    return receipt


async def launch(backup):
    entry = installation(backup)
    image, manifest = build.bundle()
    match = expected(image)
    current = release.checked(release.TARGET)
    report = {"entry": entry, "version": manifest["version"], "trial": match}
    print(json.dumps(report), file=sys.stderr, flush=True)
    async with physical.predator() as op:
        await start(op, current, image, report)
    async with observe(120, match=match) as (_, receipt):
        report["observed"] = receipt.public()
    return report


async def finish():
    async with observe() as (monitor, receipt):
        ack = await protocol.finish(monitor, receipt)
    result = {"trial": receipt.public(), "acknowledged": bool(ack.returning)}
    print(json.dumps(result), file=sys.stderr, flush=True)
    async with physical.reconnect(monitor) as op:
        result["returned"] = await inspect(op, returned=True)
    return result
