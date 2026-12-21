"""One provisioned Predator. Never send a block address or a boot option."""

import asyncio
import hmac
import json
import struct
import sys
import time
from contextlib import AsyncExitStack, asynccontextmanager

from bench import wifi_board
from bench.boot_cycle import operator
from bench.predator_note import predator
from bench.x86_ble import check
from harness import x86_touch as touch
from harness.cockpit import mouse, render
from tools import touch_observer
from tools.boot_cycle import build, release


async def message(op, now, detail, next_step):
    await render.text(op, render.update(now=now, detail=detail, next_step=next_step))


async def probe(op, prior, key):
    check(
        prior["receiver"] == touch_observer.DESKTOP_SOURCE,
        "Probe needs v0.13.2 on port 17",
    )
    program, meta = operator.program(prior, key, inspect_only=True)
    held = (await mouse.inspect(op))["phase"] in (1, 2)
    try:
        if held:
            await op.request(12, 13)
            check(not (await mouse.inspect(op))["phase"], "Mouse did not release slot")
        data, _ = await wifi_board.trial(op, program, prior, companion=True)
    finally:
        if held:
            await op.request(12, 12)
    fields = (
        "fault usb stage disk_blocks busy mbr disk_id_present type first partition_blocks single "
        "bytes_per_sector sectors_per_cluster fats hidden sectors root label flags fat32"
    )
    check(await wifi_board.ready(op) == prior, "Lost prior desktop state")
    return {
        "service": meta,
        "probe": dict(zip(fields.split(), struct.unpack("<20I", data), strict=True)),
    }


def check_return(state, expected):
    check(
        all(state[k] == expected[k] for k in ("kind", "sequence", "slot", "sha256")),
        "Returned boot differs from the selected USB image",
    )


async def restart(
    op, job, result, countdown, *, next_step="Wait for the map to return"
):
    expected = await job.next_boot(release.checked(release.BASE))
    if "receipt" in result:
        staged = result["receipt"]
        check_return(
            expected,
            {
                "slot": staged["target"],
                "sequence": staged["incoming"],
                "kind": build.TRIAL,
                "sha256": staged["candidate_sha256"],
            },
        )
    result["expected_boot"] = expected
    await message(
        op,
        "Selecting SanDisk",
        "Checking the next firmware boot",
        "Wait for USB verification",
    )
    result["selection"] = await job.select()
    print("Verified BootNext for this SanDisk", file=sys.stderr, flush=True)
    if countdown:
        print(f"Restart countdown {countdown} seconds", file=sys.stderr, flush=True)
        deadline = time.monotonic() + countdown
        for remaining in range(countdown, 0, -1):
            await message(
                op,
                f"Restart in {remaining} s",
                "SanDisk boot verified",
                "Watch for the startup screen",
            )
            await asyncio.sleep(max(0, deadline - time.monotonic() - remaining + 1))
    await message(
        op,
        "Restarting POSITRON",
        "One boot from this SanDisk",
        next_step,
    )
    await job.reboot()
    result["restart_acknowledged"] = True
    print("Restart acknowledged", file=sys.stderr, flush=True)
    # A dropped link before the deferred ACPI reset intentionally cancels it.
    await asyncio.sleep(2.5)


async def publish(op, job, current, image, confirm):
    async def progress(phase):
        await message(
            op,
            "Writing inactive image"
            if phase == operator.WRITING
            else "Checking USB copy",
            "The previous boot remains available",
            "Leave the stick connected",
        )

    receipt = await job.publish(current, image, confirm=confirm, progress=progress)
    # Keep evidence of a verified write even if a later firmware step stalls.
    print(json.dumps({"usb_verified": receipt}), file=sys.stderr, flush=True)
    return receipt


def validate(state, current, expected, restarting):
    check(not state["fault"], f"USB inspection failed {state}")
    check(
        state["phase"] == operator.READY
        and state["usb"] == state["expected_port"]
        and state["disk_blocks"] == 120126720
        and state["sha256"] == build.digest(current).hex(),
        "Unexpected boot or medium",
    )
    if (restarting or expected) and state["reboot_blocked"]:
        raise RuntimeError(operator.REASONS[state["reboot_blocked"]])
    if expected:
        check_return(state, expected)
        check(not state["selected"], "One-shot firmware selection still present")


async def managed(op, key, action, target, expected, countdown, result):
    receiver = result["receiver"]
    check(receiver in touch_observer.MANAGED_BUILDS, "Need a managed dashboard")
    current = release.checked(receiver)
    version = result["version"] = release.version(receiver)
    changing = action in ("cycle", "update")
    restarting = action in ("reboot", "cycle")
    interactive = action != "inspect"
    image = release.checked(target) if changing else current
    if changing and image == current:
        raise ValueError(
            f"Already running {version}. Use inspect to check its confirmation."
        )
    if interactive:
        check(await render.keyboard(op) == "dashboard", "Local typing in progress")
        await message(
            op,
            "USB maintenance",
            "Wired mouse pauses briefly",
            "Keep the SanDisk connected",
        )
    try:
        async with operator.maintenance(op, key) as job:
            state = await job.status(strict=False)
            result.update(service=job.meta, boot=state)
            if interactive or expected:
                validate(state, current, expected, restarting)
            if changing or action == "confirm":
                result["receipt"] = await publish(
                    op, job, current, image, action == "confirm"
                )
            if restarting:
                await restart(op, job, result, countdown)
    except Exception as error:
        if (
            interactive
            and op.state is not None
            and not result.get("restart_acknowledged")
        ):
            try:
                if await render.keyboard(op) == "dashboard":
                    await message(
                        op,
                        "USB maintenance stopped",
                        "Check the result on the ThinkPad",
                        "Keep the SanDisk connected",
                    )
            except (OSError, ValueError, RuntimeError, EOFError):
                error.add_note("Could not update the local dashboard")
        raise
    if action == "confirm":
        await message(
            op,
            f"Boot {version} confirmed",
            "USB image read back and verified",
            "Dashboard ready",
        )
    if action == "update":
        await message(
            op,
            "USB update ready",
            "Image read back and verified",
            "Next USB boot tries it once",
        )


async def run(op, action, *, target=release.PORTABLE, expected=None, countdown=0):
    prior = await wifi_board.ready(op)
    result = {
        "receiver": prior["receiver"],
        "mouse_before": (await mouse.inspect(op))["phase"],
    }
    key = touch.key_path()
    if action == "probe":
        result.update(await probe(op, prior, key))
    else:
        await managed(op, key, action, target, expected, countdown, result)
    if not result.get("restart_acknowledged"):
        result["mouse_after"] = (await mouse.inspect(op))["phase"]
    result["retries"] = op.retries
    return result


@asynccontextmanager
async def reconnect(previous, timeout=100):
    """Only retry discovery, never retransmit an update or reboot."""
    deadline = time.monotonic() + timeout
    while True:
        async with AsyncExitStack() as stack:
            try:
                op = await stack.enter_async_context(predator())
            except OSError:
                if time.monotonic() > deadline:
                    raise
                await asyncio.sleep(1)
                continue
            check(
                not hmac.compare_digest(op.key, previous.key),
                "Still on the previous boot",
            )
            yield op
            return


async def execute(action, *, target=release.PORTABLE, countdown=0):
    async with predator() as previous:
        result = await run(previous, action, target=target, countdown=countdown)
    if action not in ("cycle", "reboot"):
        return result
    async with reconnect(previous) as op:
        result["new_boot_challenge"] = True
        result["returned"] = await run(
            op,
            "confirm" if action == "cycle" else "inspect",
            expected=result["expected_boot"],
        )
    return result
