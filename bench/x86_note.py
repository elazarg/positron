"""Keep working for a disconnected minute on the x86 dashboard in QEMU."""

import argparse
import asyncio
import json
import math
import os
import struct
import tempfile
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path
from unittest.mock import patch

from bench import cockpit_focus, note_witness, touch_observer, touch_startup
from bench.operator import trial_build
from bench.x86_ble import check, panel
from harness import x86_touch as touch
from harness.cockpit import render, revisions
from harness.cockpit.revisions import Phase, RevisionPeer, Step
from harness.worlds.native.linux import Folder
from tools import build_x86, kloc, live_x86
from tools import touch_observer as observer
from tools import touch_startup as startup

GENERATION = 15
BEFORE = "first revisiom\bn\nkeep this line"
AFTER = (
    "\nedit while the peer is awaz\by\nindependent input works through a worker change"
)
REQUESTED = b"first revision\nkeep this line"
EDITED = (
    REQUESTED.decode()
    + "\nedit while the peer is away\nindependent input works through a worker change"
)
KEYS = {" ": "spc", "\n": "ret", "\b": "backspace"}


def build():
    return trial_build.build(
        ("route.h", "revision.h", "note.c"), "note.c", GENERATION, "note_entry"
    )


@asynccontextmanager
async def guest(tmp, accel, preload):
    if preload:
        async with touch_startup.dashboard(tmp, accel, preload=True) as vm:
            yield vm
    else:
        async with touch_observer.dashboard(tmp, accel, 13) as vm:
            yield vm[:4]


def scene(state, accel):
    state.update(
        generation=GENERATION,
        target="QEMU",
        operator="Linux peer",
        model="x86-64 / " + accel,
        transport="Modelled BLE",
        sampled_at=None,
        hardware=[],
        tables=None,
        now="Notebook ready",
        next="N to edit a note",
        detail="Esc opens the private pad",
        beliefs=[
            {
                "title": "Local editing",
                "detail": "Keyboard and display on this machine",
                "state": "confirmed",
            },
            {
                "title": "Revision service",
                "detail": "Keep sends one copy to the peer",
                "state": "confirmed",
            },
        ],
        events=[
            {"at": time.time(), "text": "Notebook started in RAM", "state": "active"}
        ],
    )


class Witness:
    """Keep a private, independent model of what the screen should show."""

    def __init__(self, capture, press):
        self.capture = capture
        self.press = press
        self.text = ""
        self.worker = 0
        self.frames = self.edits = 0
        self.observations = []

    async def see(self, now, next_step):
        shot = await note_witness.observe(
            self.capture, self.text, self.worker, now, next_step
        )
        self.frames += 1
        observation = [self.edits, self.worker, now, next_step]
        if not self.observations or observation[1:] != self.observations[-1][1:]:
            self.observations.append(observation)
        return shot

    async def disconnected(self, seconds):
        local = ("LOCAL DRAFT", "TAB TO KEEP A COPY")
        waiting = ("COPY REQUESTED", "WAIT FOR PEER")
        self.press("n")
        await self.see(*local)
        keys = BEFORE + AFTER
        start = time.monotonic()
        for j, ch in enumerate(keys):
            if j == len(BEFORE):
                check(self.text.encode() == REQUESTED, "Unexpected snapshot")
                self.press("tab")
                await self.see(*waiting)
            if j == len(keys) // 2:
                self.press("grave_accent")
                self.worker = 1
                await self.see(*waiting)
            await asyncio.sleep(
                max(0, start + seconds * j / (len(keys) - 1) - time.monotonic())
            )
            self.press(KEYS.get(ch, ch))
            self.text = self.text[:-1] if ch == "\b" else self.text + ch
            self.edits += 1
            await self.see(*(local if j < len(BEFORE) else waiting))
        check(self.text == EDITED, "Unexpected edit script")
        return round((time.monotonic() - start) * 1000)


class ObservedFolder(Folder):
    def __init__(self, path):
        super().__init__(path)
        self.puts = []
        self.reads = []
        self.disconnect = None
        self.cut = False

    def put(self, revision, data):
        self.puts.append(revision)
        fsync = os.fsync

        def sync(fd):
            # This hook runs inside Folder._publish between link and directory
            # sync. The numbered file is visible but put has not yet returned.
            if fd == self.fd and self.disconnect and not self.cut:
                check((self.path / self.filename(revision)).is_file(), "Early cut")
                self.disconnect()
                self.cut = True
            fsync(fd)

        with patch.object(os, "fsync", sync):
            super().put(revision, data)

    def read(self, revision):
        self.reads.append(revision)
        return super().read(revision)


async def rejected(op, action):
    try:
        await action
    except ValueError as exc:
        if not str(exc).startswith("Gate rejected command"):
            raise
        await op.request()
        return True
    raise ValueError("Expected a refusal")


async def metrics(op):
    raw = (await op.request(offset=26)).data
    edits, samples, gap, span = struct.unpack("<4I", raw)
    check(0 < edits <= 160, "Unexpected edit count")
    intervals = []
    for page in range(math.ceil(edits / 32)):
        block = (await op.request(offset=27 + page)).data
        intervals.extend(struct.unpack("<32I", block))
    return {
        "edits": edits,
        "samples": samples,
        "max_window_ms": gap,
        "edit_span_ms": span,
        "draw_us": intervals[:edits],
    }


async def exercise(tmp, accel, folder, other, seconds, preload):
    raw, meta = build()
    service = RevisionPeer(folder)
    if preload:
        base = startup.line_count(kloc.count_tree(str(build_x86.SOURCE)), preload=True)
        meta["handoff_lines"] = base + sum(meta["lines"].values())
    async with guest(tmp, accel, preload) as (radio, op, capture, press):
        receiver = await touch.identify(op)
        check(
            receiver == (observer.PRELOAD_SOURCE if preload else observer.SOURCE),
            "Unexpected receiver",
        )
        before = await touch.active_revision(op)
        check(
            before["digest"] == meta["baseline"] and not before["trial"],
            "Need the confirmed dashboard",
        )
        header = raw[: live_x86.HEADER.size]
        signed = header + live_x86.sign(tmp / "test.pem", header) + raw[len(header) :]
        active = await touch.connect(op, signed)
        check(
            active["digest"] == meta["sha256"] and not active["trial"],
            "Notebook handoff failed",
        )
        state = {}
        scene(state, accel)
        await render.render(op, state)
        press("2")
        press("esc")
        for key in "789":
            press(key)
        check(panel(capture())[0](268, 186, 3) == "789", "Initial pad mismatch")
        press("esc")
        check((await service.attach(op)).phase == Phase.IDLE, "Expected empty notebook")
        private = await rejected(op, op.request(offset=25))
        await asyncio.sleep(1.2)
        radio.disconnect()
        writes = op.transport.writes
        ui = Witness(capture, press)
        wall_ms = await ui.disconnected(seconds)
        detached = radio.advertising and writes == op.transport.writes
        op.transport.connect()
        check(
            (await revisions.status(op)).step == Step.WAIT,
            "Reconnection alone must not publish",
        )
        check(await render.keyboard(op) == "notebook", "Missing keyboard focus")
        report = await metrics(op)
        wrong = await rejected(op, RevisionPeer(other).attach(op))
        old = await service.attach(op)
        check(old.step == Step.APPEND, "Expected an append proposal")
        await ui.see("COPY REQUESTED", "AWAIT PEER CLAIM")
        press("grave_accent")
        ui.worker = 0
        await ui.see("COPY REQUESTED", "AWAIT PEER CLAIM")
        stale = await rejected(op, service.serve(op, old))
        current = await revisions.status(op)
        check(
            current.epoch != old.epoch and not folder.puts, "Stale claim had an effect"
        )
        folder.disconnect = radio.disconnect
        check(await service.serve(op, current) == Step.APPEND, "Expected one append")
        check(folder.cut and radio.advertising, "Link did not drop during put")
        await ui.see("OUTCOME UNKNOWN", "CHECK REVISION")
        press("grave_accent")
        ui.worker = 1
        await ui.see("OUTCOME UNKNOWN", "CHECK REVISION")
        press("dot")
        ui.text += "."
        ui.edits += 1
        await ui.see("OUTCOME UNKNOWN", "CHECK REVISION")
        op.transport.connect()
        pending = await revisions.status(op)
        check(
            pending.phase == Phase.SENT and pending.step == Step.WAIT,
            "Missing pending claim",
        )
        check(await rejected(op, op.request(offset=25)), "Claim offered twice")
        check(
            await service.serve(op, await service.attach(op)) == Step.CHECK,
            "Expected readback",
        )
        verified = await revisions.status(op)
        check(
            verified.phase == Phase.VERIFIED and verified.revision == 1, "Not verified"
        )
        await ui.see("COPY VERIFIED", "EDITS UNSAVED")
        check((await service.attach(op)).step == Step.WAIT, "Repeated a finished job")
        press("esc")
        view = cockpit_focus.inspect(capture())
        press("esc")
        pad_ok = panel(capture())[0](268, 186, 3) == "789"
        press("esc")
        press("n")
        await ui.see("COPY VERIFIED", "EDITS UNSAVED")
        press("esc")
        return {
            "platform": accel,
            "receiver": receiver,
            "cut_before_directory_sync": folder.cut,
            "build": meta,
            "offline_ms": wall_ms,
            "detached": detached,
            "report": report,
            "coherent_frames": ui.frames,
            "observations": ui.observations,
            "refused": {
                "before_keep": private,
                "other_folder": wrong,
                "stale_ticket": stale,
            },
            "writes": folder.puts,
            "reads": folder.reads,
            "other_writes": other.puts,
            "revision": verified.revision,
            "pad_intact": pad_ok,
            "retries": op.retries,
            "pin_restored": view["outlines"] == [2] and view["pin"] == "2",
        }


async def run(tmp, accel, seconds=62, *, preload=True):
    path = tmp / "revisions"
    with (
        closing(ObservedFolder(path)) as folder,
        closing(ObservedFolder(tmp / "other")) as other,
    ):
        result = await exercise(tmp, accel, folder, other, seconds, preload)
    # The two store handles and QEMU have exited. Reopen from the filesystem.
    files = list(path.iterdir())
    result["reopened"] = (
        files == [path / "positron-00000001.txt"] and files[0].read_bytes() == REQUESTED
    )
    return result


def score(result):
    """Check outcomes independently of whether the driver reached its last line."""
    events = len(BEFORE) + len(AFTER)
    timeline = [
        [0, 0, "LOCAL DRAFT", "TAB TO KEEP A COPY"],
        [len(BEFORE), 0, "COPY REQUESTED", "WAIT FOR PEER"],
        [events // 2, 1, "COPY REQUESTED", "WAIT FOR PEER"],
        [events, 1, "COPY REQUESTED", "AWAIT PEER CLAIM"],
        [events, 0, "COPY REQUESTED", "AWAIT PEER CLAIM"],
        [events, 0, "OUTCOME UNKNOWN", "CHECK REVISION"],
        [events, 1, "OUTCOME UNKNOWN", "CHECK REVISION"],
        [events + 1, 1, "COPY VERIFIED", "EDITS UNSAVED"],
    ]
    m = result["report"]
    timings = sorted(m["draw_us"])
    if len(timings) != events or any(type(x) is not int or x < 0 for x in timings):
        raise ValueError("Invalid edit timings")
    p95 = timings[math.ceil(0.95 * events) - 1]
    checks = {
        "minute": min(result["offline_ms"], m["edit_span_ms"]) >= 60_000,
        "disconnected": result["detached"],
        "edits": m["edits"] == events and result["coherent_frames"] == events + 10,
        "latency": p95 < 50_000,
        "graph": m["samples"] >= 60 and 1000 <= m["max_window_ms"] <= 1500,
        "handoff": result["observations"] == timeline,
        "controls": result["refused"]
        == {"before_keep": True, "other_folder": True, "stale_ticket": True},
        "interrupted": result["cut_before_directory_sync"],
        "single_copy": result["writes"] == result["reads"] == [1]
        and not result["other_writes"],
        "verified": result["revision"] == 1 and result["reopened"],
        "dashboard": result["pad_intact"] and result["pin_restored"],
    }
    return {"p95_us": p95, "max_us": timings[-1], "checks": checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument("--accel", choices=["kvm", "tcg"])
    command.add_argument(
        "--verify", type=Path, help="Rescore archived evidence offline"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--original", action="store_true", help="Use the earlier QEMU receiver"
    )
    args = parser.parse_args()
    if args.verify:
        if args.original or args.output:
            parser.error("--verify takes no run options")
        result = json.loads(args.verify.read_bytes())
    else:
        with tempfile.TemporaryDirectory() as tmp:
            result = asyncio.run(run(Path(tmp), args.accel, preload=not args.original))
    summary = score(result)
    if args.verify or args.output:
        print(json.dumps(summary, indent=2))
    if not args.verify:
        text = json.dumps(result, indent=2) + "\n"
        if args.output:
            args.output.write_text(text)
        else:
            print(text, end="")
    if not all(summary["checks"].values()):
        raise SystemExit("Notebook checks failed")


if __name__ == "__main__":
    main()
