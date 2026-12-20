"""Verify the target and install the exact notebook exercised in both USB guests."""

import json
import time
from hashlib import sha256

from bench import x86_note
from bench.x86_ble import check
from harness import x86_touch as touch
from harness.cockpit import mouse, render, screen, state
from tools import live_x86, touch_observer

SOURCE = x86_note.SOURCE
RECEIVER = touch_observer.PRELOAD_SOURCE
# These historical guest rows identify the image. Some dashboard and link
# checks were recorded only as flags and cannot be independently replayed.
HISTORICAL = {
    "kvm": "9bbc76089daadfc9c82e62aa1c9f0621b8ccb8320bd5f1646bcb895d74d5acce",
    "tcg": "84bf3770664e073942c7f745ffbd502d1084bf672eea671cb07acb13fa3e89e6",
}


def measured():
    raw, meta = x86_note.build()
    base = touch_observer.MANIFEST.parent.parent / "workspace"
    for accel in ("kvm", "tcg"):
        recorded = (base / f"x86-preload-{accel}.json").read_bytes()
        check(sha256(recorded).hexdigest() == HISTORICAL[accel], "Guest record changed")
        row = json.loads(recorded)
        check(
            row["platform"] == accel
            and row["receiver"] == RECEIVER
            and row["build"]["sha256"] == meta["sha256"]
            and all(x86_note.score(row)["reported_checks"].values()),
            "Notebook differs from the measured guest",
        )
    header = raw[: live_x86.HEADER.size]
    magic, generation, length, entry, flags, digest = live_x86.HEADER.unpack(header)
    body = raw[len(header) :]
    check(
        magic == b"POSLIVE1"
        and generation == x86_note.GENERATION
        and not flags
        and 0 <= entry < length == len(body) <= live_x86.BANK
        and digest == sha256(body).digest()
        and digest.hex() == meta["sha256"],
        "Unexpected notebook build",
    )
    return (
        header,
        body,
        {
            "source_revision": SOURCE,
            "generation": generation,
            "header_sha256": sha256(header).hexdigest(),
            "sha256": digest.hex(),
            "body_bytes": length,
            "handoff_lines": row["build"]["handoff_lines"],
        },
    )


async def version(op, generation, digest, staged=0):
    check(await touch.identify(op) == RECEIVER, "Expected the USB service receiver")
    current = await touch.active_revision(op)
    check(
        current["generation"] == generation
        and current["digest"] == digest
        and not current["trial"]
        and current["staged"] == staged
        and current["enabled"],
        "Different dashboard or update in progress",
    )


async def ready(op, *, physical, staged=0):
    await version(op, 13, touch_observer.GEN13_SHA, staged)
    check(await render.keyboard(op) == "dashboard", "Leave the local pad first")
    check(not (await render.status(op))["received"], "Layout upload in progress")
    panel = await screen.reading(op)
    check(not panel["asleep"] and not panel["idle"], "Wake the dashboard first")
    phase = (await mouse.inspect(op))["phase"]
    check(phase in (0, 4), "Notebook needs an inactive wired mouse")
    descriptor = None
    if physical:
        pad = await touch.sample(op)
        check(pad["mode"] == 4 and not pad["error"], "Expected the active touchpad")
        descriptor = await state.pad_descriptor(op, pad)
    return {
        "receiver": RECEIVER,
        "generation": 13,
        "pin": (await render.focus(op))["pin"],
        "mouse_phase": phase,
        "touchpad_checked": physical,
    }, descriptor


async def install(op, key, *, physical):
    header, body, build = measured()
    before, descriptor = await ready(op, physical=physical)
    signed = header + live_x86.sign(key, header) + body

    async def recheck():
        # The previous dashboard is still running. If the user changed
        # focus during upload, discard only this unactivated candidate.
        try:
            _, current = await ready(op, physical=physical, staged=len(signed))
            check(current == descriptor, "Touchpad changed during upload")
        except ValueError:
            await version(op, 13, touch_observer.GEN13_SHA, len(signed))
            await op.request(13, 65533)
            raise

    await touch.connect(op, signed, before_activate=recheck)
    await version(op, build["generation"], build["sha256"])
    if descriptor:
        await state.bind_pad(op, descriptor, build["generation"])
        pad = await touch.sample(op)
        check(pad["mode"] == 4 and not pad["error"], "Check the touchpad after handoff")
    view = await state.snapshot(op)
    view.update(
        target="Predator" if physical else "QEMU",
        model="Acer PH315-52" if physical else "USB boot rehearsal",
        operator="ThinkPad" if physical else "Linux peer",
        now="Notebook ready",
        next="2 pin CPU / N note",
        detail="Test folder / RAM only on this laptop",
        events=[
            {"at": time.time(), "text": "Wait for IDLE / 2 then N / type sun"},
            {"at": time.time(), "text": "Tab to keep / type rise / key below Esc"},
        ],
    )
    await render.render(op, view)
    return before, build
