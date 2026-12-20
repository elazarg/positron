"""Use both the x86 notebook and a signed background program in QEMU."""

import argparse
import asyncio
import json
import tempfile
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from bench import companion, note_witness, notebook_boot, wifi_load
from bench import touch_startup as boot
from bench.cockpit_witness import DIM, WHITE, reader
from bench.notebook_boot import DRAFT, SAMPLE
from bench.operator import note_companion as service
from bench.operator import note_image
from bench.operator.note_folder import ObservedFolder
from bench.x86_ble import check
from bench.x86_note import rejected
from harness.cockpit import render
from harness.cockpit.revisions import Phase, RevisionPeer, Step


async def queued(op, peer, press, view):
    check((await peer.attach(op)).phase == Phase.IDLE, "Old request")
    await rejected(op, op.request(offset=peer.pages.payload))
    press("2")
    press("n")
    for key in SAMPLE:
        press(key)
    await rejected(op, op.request(offset=peer.pages.payload))
    press("tab")
    pending = await peer.status(op)
    check(pending.step == Step.APPEND, "Missing request")
    for key in DRAFT[len(SAMPLE) :]:
        press(key)
    press("grave_accent")
    request = await peer.status(op)
    check(
        request.epoch != pending.epoch and request.step == Step.APPEND,
        "Stale selection",
    )
    await rejected(op, op.request(12, 19, pending.ticket))
    check(
        (await op.request(offset=peer.pages.payload)).data == SAMPLE.encode(),
        "Unselected edit exposed",
    )
    await note_witness.observe(view, DRAFT, 1, "COPY REQUESTED", "AWAIT PEER CLAIM")
    return request


async def station(op, build, program, mode, peer, request, press, view, screen):
    # Read the real service reports with a frozen selection on the same link.
    state = await wifi_load.feed(op, False, mode)
    check(
        state["loaded"]["stage"] == 0 and await peer.status(op) == request,
        "Service changed the request",
    )
    event = {
        "v": 1,
        "seq": 1,
        "source": "Wi-Fi",
        "state": "blocked",
        "now": "No Wi-Fi device",
        "evidence": "Note via Bluetooth",
        "next": "N to resume note",
    }
    card = service.Card(op, build, program, event)
    await rejected(op, op.request(12, 17, card.packet))
    check(
        await card.present() is None and not await render.wifi_report(op),
        "Edit during typing",
    )
    check(await peer.serve(op, request) == Step.APPEND, "Copy failed")
    check(
        (await wifi_load.feed(op, False, mode))["loaded"] == state["loaded"],
        "Service changed",
    )
    check(await peer.serve(op, await peer.status(op)) == Step.CHECK, "Missing check")
    await note_witness.observe(view, DRAFT, 1, "COPY VERIFIED", "EDITS UNSAVED")
    await service.running(op, program)
    press("esc")
    edited = await card.present()
    check(
        edited["effect"] == "applied" and edited["wifi_card"] == card.fields,
        "Card not delivered",
    )
    before = await render.details(op)
    press("tab")
    check((await render.status(op))["performance"], "Cannot open stats")
    press("tab")
    check(
        (await render.details(op))["flips"] == before["flips"] + 2, "Lost a view switch"
    )
    press("6")
    shot = view()
    read = reader(shot)
    check(
        read(493, 179, 20, WHITE) == read(454, 420, 20, WHITE) == card.fields["now"],
        "Missing Wi-Fi card or focus panel",
    )
    check(
        read(660, 178, 22, WHITE, 2) == event["next"].upper()
        and read(454, 433, 24, DIM) == card.fields["evidence"],
        "Missing transport or instruction to return to the note",
    )
    if screen:
        screen.parent.mkdir(parents=True, exist_ok=True)
        screen.write_bytes(shot)
    press("2")
    press("n")
    await note_witness.observe(view, DRAFT, 1, "COPY VERIFIED", "EDITS UNSAVED")
    await service.stop(op, build)
    return {
        "radio_stage": state["loaded"]["stage"],
        "reports_with_pending_copy": True,
        "dashboard_edit_deferred": True,
        "visible_after_tab": card.fields["now"],
        "detail": card.fields["evidence"],
        "next": event["next"].upper(),
    }


async def counted(op, build, peer, request, folder, radio, view, press):
    first, actions, stops = await companion.counts(op)
    check(actions == stops == 0, "Unexpected previous service")
    press("x")
    await note_witness.observe(
        view, DRAFT + "x", 1, "COPY REQUESTED", "AWAIT PEER CLAIM"
    )
    await op.request(12, 32768)
    press("backspace")
    await note_witness.observe(view, DRAFT, 1, "COPY REQUESTED", "AWAIT PEER CLAIM")
    last, actions, stops = await companion.counts(op)
    check(last > first and actions == 1 and stops == 0, "No independent service turns")
    folder.disconnect = radio.disconnect
    check(
        await peer.serve(op, request) == Step.APPEND and folder.cut,
        "Missing interruption",
    )
    await note_witness.observe(view, DRAFT, 1, "OUTCOME UNKNOWN", "CHECK REVISION")
    radio.wait(lambda: radio.advertising, 6)
    resumed = await boot.connect(radio, build["receiver"])
    await service.foreground(resumed, build)
    check((await peer.status(resumed)).phase == Phase.SENT, "Lost issued revision")
    action = await peer.resume(resumed)
    check(
        await peer.serve(resumed, action) == Step.CHECK, "Did not resolve original slot"
    )
    return resumed


async def exercise(
    accel, profile, image, files, build, programs, mode, firmware, screen=None
):
    with (
        tempfile.TemporaryDirectory() as directory,
        closing(ObservedFolder(Path(directory))) as folder,
        boot.guest(accel, image, files, profile=profile) as (radio, capture, press),
    ):

        def view():
            return profile.viewport(capture())

        radio.wait(lambda: radio.advertising, 50)
        await asyncio.sleep(1)
        notebook_boot.offline_map(view(), profile, build["generation"])
        op = await boot.connect(radio, build["receiver"])
        await service.foreground(op, build)
        program = programs[mode]
        extra = {}
        if mode == "counter":
            extra["older_refused"] = await service.controls(op, build, programs)

        async def verify_cache():
            return await service.preflight(
                op, build, programs["preflight"], firmware, profile == boot.PREDATOR
            )

        before = await verify_cache()
        peer = RevisionPeer(folder, pages=note_image.reports(build["generation"]))
        await service.start(op, build, program)
        request = await queued(op, peer, press, view)
        retries = 0
        if mode == "counter":
            original = op
            op = await counted(op, build, peer, request, folder, radio, view, press)
            retries = original.retries
            await note_witness.observe(view, DRAFT, 1, "COPY VERIFIED", "EDITS UNSAVED")
            press("esc")
            await service.start(op, build, program)
            _, actions, stops = await companion.counts(op)
            check(actions == stops == 1, "Service stopped more or less than once")
            await service.stop(op, build)
            press("n")
            extra.update(
                turns_during_typing=True, disconnect_stops=stops, actions=actions
            )
        else:
            extra = await station(
                op, build, program, mode, peer, request, press, view, screen
            )
        final = await peer.status(op)
        check(
            final.phase == Phase.VERIFIED and final.revision == 1,
            "Unexpected final revision",
        )
        await rejected(op, op.request(offset=peer.pages.payload))
        await rejected(op, op.request(offset=24))
        await rejected(op, op.request(offset=25))
        await note_witness.observe(view, DRAFT, 1, "COPY VERIFIED", "EDITS UNSAVED")
        press("x")
        await note_witness.observe(
            view, DRAFT + "x", 1, "COPY VERIFIED", "EDITS UNSAVED"
        )
        press("esc")
        after = await verify_cache()
        check(after == before and await peer.status(op) == final, "Guest state changed")
        press("n")
        await note_witness.observe(
            view, DRAFT + "x", 1, "COPY VERIFIED", "EDITS UNSAVED"
        )
        files_on_disk = list(folder.path.iterdir())
        check(
            files_on_disk == [folder.path / folder.filename(1)],
            "Unexpected directory contents",
        )
        stored = files_on_disk[0].read_bytes()
        check(
            stored == SAMPLE.encode() and folder.reads == folder.puts == [1],
            "Wrong stored revision",
        )
        await service.foreground(op, build)
        retries += op.retries
        check(retries == 0, "Unexpected transport retry")
        return {
            "accel": accel,
            "profile": profile.name,
            "mode": mode,
            "before": before,
            "after": after,
            "request_pages": list(peer.pages.value),
            "puts": folder.puts,
            "reads": folder.reads,
            "revision_sha256": sha256(stored).hexdigest(),
            "draft_bytes": len(DRAFT) + 1,
            "worker": "B",
            "phase": final.phase.name,
            "retries": retries,
            **extra,
        }


async def run(tmp, accelerators, screens=None):
    key, image, correct, wrong, build = notebook_boot.prepare(tmp, note_image.SHARED)
    programs = service.programs(tmp, key, build)
    firmware = (tmp / "firmware").read_bytes()
    results = []
    for accel in accelerators:
        for profile in notebook_boot.PROFILES:
            for mode in service.MODES:
                screen = (
                    screens / f"{accel}-{profile.name.lower()}-{mode}.ppm"
                    if screens
                    else None
                )
                results.append(
                    await exercise(
                        accel,
                        profile,
                        image,
                        correct,
                        build,
                        programs,
                        mode,
                        firmware,
                        screen,
                    )
                )
    record = await notebook_boot.matrix(
        accelerators, screens, image, correct, wrong, build
    )
    return record | {
        "fixture_sources": service.sources(),
        "programs": {k: v.record() for k, v in programs.items()},
        "sessions": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--screens", type=Path, help="save verified guest frames")
    args = parser.parse_args()
    accelerators = ("kvm", "tcg") if args.accel == "both" else (args.accel,)
    with tempfile.TemporaryDirectory() as tmp:
        record = asyncio.run(run(Path(tmp), accelerators, args.screens))
    text = json.dumps(record, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
