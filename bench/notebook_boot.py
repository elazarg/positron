"""Cold boot the mouse-capable notebook in QEMU on both laptop profiles."""

import argparse
import asyncio
import json
import tempfile
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from bench import note_witness
from bench import touch_startup as boot
from bench.cockpit_focus import BLUE
from bench.cockpit_witness import DIM, WHITE, reader
from bench.operator import note_image
from bench.operator.note_folder import ObservedFolder
from bench.x86_ble import check, panel
from bench.x86_note import rejected
from harness import ble_art
from harness import x86_touch as touch
from harness.cockpit import mouse, render
from harness.cockpit.revisions import Phase, RevisionPeer, Step
from harness.x86_boot import GLYPHS
from tools import live_x86, touch_startup, x86_ble_kit, x86_media

PROFILES = (boot.PREDATOR, boot.THINKPAD)
SAMPLE = "sun"
DRAFT = SAMPLE + "rise"


def guest_files():
    files = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
    files[ble_art.NAME] = ble_art.encode(ble_art.theme())
    files["AUDIO.KEY"] = bytes(range(16))
    return files


def offline_map(shot, profile, generation):
    read = reader(shot)
    label = "9560 FW ON USB /" if profile == boot.PREDATOR else "INTEL CNVI / OFFLINE"
    check(
        read(29, 68, len(profile.name), WHITE, 2) == profile.name.upper(),
        "Wrong laptop map",
    )
    check(read(493, 179, len(label), DIM) == label, "Wrong Wi-Fi card")
    check(
        read(660, 297, 13, WHITE, 2) == f"GENERATION {generation}", "Missing generation"
    )
    check(read(660, 178, 12, WHITE, 2) == "N FOR A NOTE", "Missing edit hint")
    return boot.map_pixels(shot)


def keyboard_label(shot, profile):
    # The receiver status strip is above the logical dashboard viewport.
    _, pixel = panel(shot, full=True)
    scale = min(1920 // 544, profile.height // 384)
    x = 1920 // scale // 2 - 39
    for i, ch in enumerate("KEYBOARD"):
        rows = tuple(
            sum(
                (pixel(x + 6 * i + c, 4 + r) == b"\x61\xdd\xeb") << (4 - c)
                for c in range(5)
            )
            for r in range(7)
        )
        check(GLYPHS.get(rows) == ch, "Receiver called the note a private pad")


async def partial(op, profile):
    # Start a different, valid drawing and stop a byte before completion.
    # This used to occupy most of the runtime's zero-initialized data.
    scene = touch_startup.scene(False, preload=True, thinkpad=profile != boot.THINKPAD)
    await op.request(12, 10, scene[:6])
    data = scene[6:-1]
    for i in range(0, len(data), 128):
        await op.request(12, 256 + i, data[i : i + 128])
    check((await render.status(op))["received"] == len(data), "Missing partial drawing")
    return len(data)


async def fallback(accel, profile, image, files, build):
    receiver = build["receiver"]
    with boot.guest(accel, image, files, profile=profile) as (radio, _, _):
        radio.wait(lambda: radio.advertising, 50)
        await asyncio.sleep(1)
        op = await boot.connect(radio, receiver)
        version = await touch.revision(op)
        check(
            version["generation"] == 1
            and version["enabled"]
            and not version["trial"]
            and not version["staged"]
            and not op.retries,
            "An unrelated public key should leave the local console available",
        )
        await rejected(
            op, op.request(offset=note_image.reports(build["generation"]).request)
        )
        return version["generation"]


async def exercise(accel, profile, image, files, build, *, after_claim, screens):
    with (
        tempfile.TemporaryDirectory() as directory,
        closing(ObservedFolder(Path(directory))) as folder,
        boot.guest(accel, image, files, profile=profile) as (radio, capture, press),
    ):

        def view():
            return profile.viewport(capture())

        radio.wait(lambda: radio.advertising, 50)
        await asyncio.sleep(1)
        before = offline_map(view(), profile, build["generation"])
        check(
            radio.ddc == files[radio.firmware + ".DDC"] and radio.fragments,
            "Wrong radio",
        )
        press("tab")
        check(boot.map_pixels(view()) != before, "Tab did not switch views")
        press("tab")
        check(boot.map_pixels(view()) == before, "Tab did not restore the map")
        press("n")
        keyboard_label(capture(), profile)
        read = reader(view())
        check(
            read(454, 435, 20, BLUE) == "TYPING IN NOTE"
            and read(29, 340, 47, BLUE) == "ATTACH A FOLDER TO KEEP A COPY",
            "Wrong offline controls",
        )
        press("esc")
        press("2")
        press("n")
        for key in SAMPLE:
            press(key)
        await note_witness.observe(view, SAMPLE, 0, "LOCAL DRAFT", "KEEP EDITING")
        press("esc")
        op = await boot.connect(radio, build["receiver"])
        version = await touch.revision(op)
        check(
            version["generation"] == build["generation"]
            and version["enabled"]
            and version["digest"] == build["runtime_sha256"]
            and not version["trial"]
            and not version["staged"],
            "Unexpected cold boot",
        )
        check(await render.keyboard(op) == "dashboard", "Esc failed")
        check((await mouse.inspect(op))["phase"] == 0, "Unexpected mouse")
        await op.request(12, 12)
        refusal = await mouse.inspect(op)
        check(
            refusal["phase"] == 3 and not refusal["reports"],
            "Unexpected USB controller",
        )
        await op.request(12, 13)
        peer = RevisionPeer(folder, pages=note_image.reports(build["generation"]))
        check((await peer.attach(op)).phase == Phase.IDLE, "Unexpected request")
        await rejected(op, op.request(offset=peer.pages.payload))
        press("n")
        press("tab")
        for key in DRAFT[len(SAMPLE) :]:
            press(key)
        press("grave_accent")
        await note_witness.observe(view, DRAFT, 1, "COPY REQUESTED", "AWAIT PEER CLAIM")
        queued = await peer.status(op)
        check(queued.step == Step.APPEND, "No selection before the interrupted upload")
        press("esc")
        committed = boot.map_pixels(view())
        received = await partial(op, profile)
        press("n")
        await note_witness.observe(view, DRAFT, 1, "COPY REQUESTED", "AWAIT PEER CLAIM")
        await rejected(op, op.request(12, 11))
        press("esc")
        check(boot.map_pixels(view()) == committed, "Partial upload replaced the map")
        check(not (await render.status(op))["received"], "Partial upload still pending")
        await rejected(op, op.request(12, 11))
        press("n")
        await note_witness.observe(view, DRAFT, 1, "COPY REQUESTED", "AWAIT PEER CLAIM")
        request = await peer.status(op)
        check(request == queued and request.revision == 1, "Pending copy changed")
        check(
            (await op.request(offset=peer.pages.payload)).data == SAMPLE.encode(),
            "Unselected bytes",
        )
        if after_claim:
            folder.disconnect = radio.disconnect
            check(
                await peer.serve(op, request) == Step.APPEND and folder.cut,
                "No lost reply",
            )
            await note_witness.observe(
                view, DRAFT, 1, "OUTCOME UNKNOWN", "CHECK REVISION"
            )
        else:
            radio.disconnect()
        press("f2")
        radio.wait(lambda: radio.advertising, 6)
        await asyncio.sleep(1)
        resumed = await boot.recover(radio, capture, build["receiver"])
        check(
            resumed.key != op.key and await touch.revision(resumed) == version,
            "F2 failed",
        )
        pending = await peer.status(resumed)
        check(
            pending.folder == peer.folder
            and pending.step == Step.WAIT
            and pending.phase == (Phase.SENT if after_claim else Phase.WAITING)
            and pending.epoch != request.epoch,
            "Rekey lost the request or reused an offer",
        )
        await rejected(resumed, resumed.request(12, 19, request.ticket))
        await rejected(resumed, resumed.request(offset=peer.pages.payload))
        press("2")
        press("n")
        message = (
            ("OUTCOME UNKNOWN", "CHECK REVISION")
            if after_claim
            else ("COPY REQUESTED", "WAIT FOR PEER")
        )
        await note_witness.observe(view, DRAFT, 1, *message)
        action = await peer.resume(resumed)
        if not after_claim:
            check(
                await peer.serve(resumed, action) == Step.APPEND,
                "No append after recovery",
            )
            action = await peer.status(resumed)
        check(await peer.serve(resumed, action) == Step.CHECK, "No read after recovery")
        final = await peer.status(resumed)
        check(final.phase == Phase.VERIFIED and final.revision == 1, "Unverified copy")
        frame = await note_witness.observe(
            view, DRAFT, 1, "COPY VERIFIED", "EDITS UNSAVED"
        )
        read = reader(frame)
        check(
            read(454, 477, 24, DIM) == "ESC FOR MAP CONTROLS"
            and read(29, 340, 47, BLUE) == "TAB   KEEP THIS COPY ON PAIRED PEER",
            "Dashboard shortcuts shown inside note",
        )
        if screens and after_claim:
            # Only the verified synthetic note. F2 frames contain a guest key.
            screens.mkdir(parents=True, exist_ok=True)
            (screens / f"{accel}-{profile.name.lower()}.ppm").write_bytes(frame)
        press("0")
        press("p")
        await note_witness.observe(
            view, DRAFT + "0p", 1, "COPY VERIFIED", "EDITS UNSAVED"
        )
        press("backspace")
        press("backspace")
        stored = (folder.path / folder.filename(1)).read_bytes()
        check(
            folder.puts == folder.reads == [1] and stored == SAMPLE.encode(),
            "Wrong revision",
        )
        press("esc")
        press("esc")
        for key in "789":
            press(key)
        check(panel(capture())[0](268, 186, 3) == "789", "Wrong private pad")
        press("esc")
        press("n")
        await note_witness.observe(view, DRAFT, 1, "COPY VERIFIED", "EDITS UNSAVED")
        check(not (op.retries + resumed.retries), "Unexpected transport retry")
        return {
            "accel": accel,
            "profile": profile.name,
            "height": profile.height,
            "offline_map_sha256": sha256(before).hexdigest(),
            "offline_keys": len(SAMPLE),
            "partial_bytes_discarded": received,
            "committed_map_restored": True,
            "mouse_phase": refusal["phase"],
            "rekey_phase": pending.phase.name,
            "stale_ticket_refused": True,
            "draft_bytes": len(DRAFT),
            "frozen_bytes": len(stored),
            "revision_sha256": sha256(stored).hexdigest(),
            "worker": "B",
            "puts": folder.puts,
            "reads": folder.reads,
            "phase": final.phase.name,
            "private_pad_round_trip": True,
            "map_shortcuts_typed": True,
            "retries": op.retries + resumed.retries,
        }


def prepare(tmp, generation):
    key, other = tmp / "guest.pem", tmp / "other.pem"
    live_x86.generate(key)
    live_x86.generate(other)
    loader, build = note_image.assemble(tmp, key, generation)
    image = x86_media.build(loader)
    files = guest_files()
    correct = files | {"UPDATE.PUB": live_x86.public(key)}
    wrong = files | {"UPDATE.PUB": live_x86.public(other)}
    return key, image, correct, wrong, build


async def matrix(accelerators, screens, image, correct, wrong, build):
    results, controls = [], []
    for accel in accelerators:
        for profile in PROFILES:
            for after_claim in (False, True):
                results.append(
                    await exercise(
                        accel,
                        profile,
                        image,
                        correct,
                        build,
                        after_claim=after_claim,
                        screens=screens,
                    )
                )
            generation = await fallback(accel, profile, image, wrong, build)
            controls.append(
                {
                    "accel": accel,
                    "profile": profile.name,
                    "other_key_generation": generation,
                }
            )
    return {"build": build, "guests": results, "controls": controls}


async def run(tmp, accelerators, screens=None):
    _, image, correct, wrong, build = prepare(tmp, note_image.GENERATION)
    return await matrix(accelerators, screens, image, correct, wrong, build)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg", "both"), default="both")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--screens", type=Path, help="save only the final synthetic note views"
    )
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
