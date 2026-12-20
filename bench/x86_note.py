"""Keep working for a disconnected minute on the x86 dashboard in QEMU."""

import argparse
import asyncio
import json
import math
import struct
import subprocess
import tempfile
import time
from contextlib import asynccontextmanager, closing
from hashlib import sha256
from pathlib import Path

from bench import cockpit_focus, note_witness, touch_observer, touch_startup
from bench.operator import trial_build
from bench.operator.note_folder import ObservedFolder
from bench.x86_ble import check, panel
from harness import x86_ble as ble, x86_touch as touch
from harness.cockpit import render, revisions
from harness.cockpit.revisions import Phase, RevisionPeer, Step
from tools import build_x86, kloc, live_x86
from tools import touch_observer as observer
from tools import touch_startup as startup

GENERATION = 15
SOURCE = "44ea5acb6b031d89373c6aebe26683c0a8bbceb4"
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


def measured_source():
    """Generation 15 includes the per-edit timing log and a mouse stub."""
    return subprocess.check_output(
        ["git", "show", f"{SOURCE}:bench/operator/note.c"], cwd=build_x86.ROOT
    )


def build():
    return trial_build.build(
        ("route.h", "revision.h"),
        "note.c",
        GENERATION,
        "note_entry",
        archived={"note.c": measured_source()},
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
        self.samples = []

    async def see(self, now, next_step):
        shot = await note_witness.observe(
            self.capture, self.text, self.worker, now, next_step
        )
        self.samples.append(note_witness.sample(shot))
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
        start = time.monotonic_ns()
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
                max(0, seconds * j / (len(keys) - 1) - (time.monotonic_ns() - start) / 1e9)
            )
            self.press(KEYS.get(ch, ch))
            self.text = self.text[:-1] if ch == "\b" else self.text + ch
            self.edits += 1
            await self.see(*(local if j < len(BEFORE) else waiting))
        check(self.text == EDITED, "Unexpected edit script")
        self.interval = [start, time.monotonic_ns()]
        return round((self.interval[1] - start) / 1e6)


class TransportLog:
    """Record the three public command fields needed for refusal checks.

    The operator authenticates the replies. Keep neither packet payloads
    nor session material, only refused operations and notebook status.
    """

    def __init__(self, transport):
        self.transport = transport
        self.refusals = []
        self.statuses = []

    def __getattr__(self, name):
        return getattr(self.transport, name)

    async def transfer(self, packet):
        reply = await self.transport.transfer(packet)
        _, operation, offset = struct.unpack_from("<IBH", packet)
        _, refused, *_ = ble.HEADER.unpack_from(reply)
        if refused:
            self.refusals.append([operation, offset, refused])
        elif operation == ble.SYNC and offset == 24:
            _, _, revision, epoch, step, phase = revisions.STATUS.unpack_from(reply, ble.HEADER.size)
            self.statuses.append([revision, epoch, step, phase])
        return reply

    def link(self, radio):
        return [self.connections, self.writes, radio.advertising]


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


async def visible(read, ready):
    """Wait for a readable screen after a key without selecting the right value."""
    end = time.monotonic() + 2
    while True:
        value = read()
        if ready(value) or time.monotonic() >= end:
            return value
        await asyncio.sleep(.025)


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
        def read_pad():
            return panel(capture())[0](268, 186, 3)

        check(await visible(read_pad, str.isdecimal) == "789", "Initial pad mismatch")
        press("esc")
        log = op.transport = TransportLog(op.transport)
        check((await service.attach(op)).phase == Phase.IDLE, "Expected empty notebook")
        private = await rejected(op, op.request(offset=25))
        await asyncio.sleep(1.2)
        radio.disconnect()
        before_offline = log.link(radio)
        ui = Witness(capture, press)
        wall_ms = await ui.disconnected(seconds)
        after_offline = log.link(radio)
        detached = radio.advertising and before_offline == after_offline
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
        def disconnect():
            radio.disconnect()
            folder.trace.append(["disconnect", radio.advertising])

        folder.disconnect = disconnect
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
        view = await visible(lambda: cockpit_focus.inspect(capture(), target="QEMU"),
                             lambda v: v["view"] == "map" and v["pin"] is not None)
        press("esc")
        pad = await visible(read_pad, str.isdecimal)
        pad_ok = pad == "789"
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
            "witness": {
                "interval_ns": ui.interval,
                "links": [before_offline, after_offline],
                "frames": ui.samples,
                "refusals": log.refusals,
                "statuses": log.statuses,
                "store": folder.trace,
                "other_store": other.trace,
                "view": view["view"],
                "pin": view["pin"],
                "outlines": view["outlines"],
                "pad_sha256": sha256(pad.encode()).hexdigest() if pad else None,
            },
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
        closing(ObservedFolder(path, trace=[])) as folder,
        closing(ObservedFolder(tmp / "other", trace=[])) as other,
    ):
        result = await exercise(tmp, accel, folder, other, seconds, preload)
    # The two store handles and QEMU have exited. Reopen from the filesystem.
    files = list(path.iterdir())
    result["witness"]["reopened"] = [
        [file.name, sha256(file.read_bytes()).hexdigest()] for file in sorted(files)
    ]
    result["reopened"] = (
        files == [path / "positron-00000001.txt"] and files[0].read_bytes() == REQUESTED
    )
    return result


def frame_script():
    """Replay the fixed synthetic key script independently of the live driver."""
    local = ("LOCAL DRAFT", "TAB TO KEEP A COPY")
    waiting = ("COPY REQUESTED", "WAIT FOR PEER")
    claim = ("COPY REQUESTED", "AWAIT PEER CLAIM")
    uncertain = ("OUTCOME UNKNOWN", "CHECK REVISION")
    verified = ("COPY VERIFIED", "EDITS UNSAVED")
    text = ""
    yield text, 0, *local
    for index, key in enumerate(BEFORE + AFTER):
        worker = int(index >= (len(BEFORE) + len(AFTER)) // 2)
        if index in (len(BEFORE), (len(BEFORE) + len(AFTER)) // 2):
            yield text, worker, *waiting
        text = text[:-1] if key == "\b" else text + key
        yield text, worker, *(local if index < len(BEFORE) else waiting)
    for worker in (1, 0):
        yield EDITED, worker, *claim
    for worker in (0, 1):
        yield EDITED, worker, *uncertain
    for state in (uncertain, verified, verified):
        yield EDITED + ".", 1, *state


def _equal(observed, expected):
    # JSON distinguishes booleans from integer status codes.
    return json.dumps(observed, sort_keys=True) == json.dumps(expected, sort_keys=True)


def witness_checks(witness, offline_ms):
    if witness is None:
        return dict.fromkeys(("minute", "disconnected", "edits", "handoff", "controls",
                              "interrupted", "single_copy", "verified", "dashboard"))
    start, end = witness["interval_ns"]
    before, after = witness["links"]
    frames = witness["frames"]
    scripted = list(frame_script())
    pixels = len(frames) == len(scripted) and all(
        all(note_witness.compare(frame, *state).values())
        for frame, state in zip(frames, scripted, strict=True)
    )
    statuses = witness["statuses"]
    # The first attach and the disconnected proposal carry no revision.
    expected = [[0, Step.WAIT, Phase.IDLE], [0, Step.WAIT, Phase.WAITING],
                [1, Step.APPEND, Phase.WAITING], [1, Step.APPEND, Phase.WAITING],
                [1, Step.WAIT, Phase.SENT], [1, Step.CHECK, Phase.SENT],
                [1, Step.WAIT, Phase.VERIFIED], [1, Step.WAIT, Phase.VERIFIED]]
    states = [[revision, step, phase] for revision, epoch, step, phase in statuses]
    epochs = [row[1] for row in statuses]
    handoff = (_equal(states, expected) and all(type(x) is int and x >= 0 for x in epochs)
               and all(a < b for a, b in zip(epochs, epochs[1:])))
    file = "positron-00000001.txt"
    digest = sha256(REQUESTED).hexdigest()
    trace = witness["store"]
    return {
        "minute": (type(start) is type(end) is int and 0 <= start < end
                   and end - start >= 60_000_000_000 and round((end - start) / 1e6) == offline_ms),
        "disconnected": (_equal(before, after) and len(before) == 3 and before[2] is True
                         and all(type(n) is int and n > 0 for n in before[:2])),
        "edits": pixels,
        "handoff": handoff and pixels,
        "controls": _equal(witness["refusals"], [[ble.SYNC, 25, 1], [12, 18, 1],
                                                 [12, 19, 1], [ble.SYNC, 25, 1]]),
        "interrupted": _equal(trace[1:4], [["linked", file], ["disconnect", True],
                                             ["directory synced", file]]),
        "single_copy": (len(trace) == 5 and _equal(trace[0], ["put", 1, digest])
                        and _equal(trace[-1], ["read", 1, digest]) and witness["other_store"] == []),
        "verified": handoff and witness["reopened"] == [[file, digest]],
        "dashboard": (witness["view"] == "map" and witness["pin"] == "2" and witness["outlines"] == [2]
                      and witness["pad_sha256"] == sha256(b"789").hexdigest()),
    }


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
    counters = (result["offline_ms"], result["coherent_frames"], m["samples"],
                m["edits"], m["edit_span_ms"], m["max_window_ms"])
    if any(type(value) is not int or value < 0 for value in counters):
        raise ValueError("Invalid notebook counters")
    timings = sorted(m["draw_us"])
    if len(timings) != events or any(type(x) is not int or x < 0 for x in timings):
        raise ValueError("Invalid edit timings")
    p95 = timings[math.ceil(0.95 * events) - 1]
    reported = {
        "minute": min(result["offline_ms"], m["edit_span_ms"]) >= 60_000,
        "disconnected": result["detached"],
        "edits": m["edits"] == events and result["coherent_frames"] == events + 10,
        "latency": p95 < 50_000,
        "graph": m["samples"] >= 60 and 1000 <= m["max_window_ms"] <= 1500,
        "handoff": result["observations"] == timeline,
        "controls": _equal(result["refused"], {"before_keep": True, "other_folder": True, "stale_ticket": True}),
        "interrupted": result["cut_before_directory_sync"],
        "single_copy": _equal([result["writes"], result["reads"], result["other_writes"]], [[1], [1], []]),
        "verified": _equal(result["revision"], 1) and result["reopened"],
        "dashboard": result["pad_intact"] is True and result["pin_restored"],
    }
    observed = witness_checks(result.get("witness"), result["offline_ms"])
    checks = {key: value is True and observed.get(key, True) for key, value in reported.items()}
    return {"p95_us": p95, "max_us": timings[-1], "reported_checks": reported, "checks": checks}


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
        try:
            result = json.loads(args.verify.read_bytes())
        except (ValueError, OSError) as exc:
            parser.error(f"Cannot read notebook evidence: {exc}")
    else:
        if args.output and args.output.exists():
            parser.error("Choose a new output path")
        with tempfile.TemporaryDirectory() as tmp:
            result = asyncio.run(run(Path(tmp), args.accel, preload=not args.original))
    try:
        summary = score(result)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
        parser.error(f"Invalid notebook evidence: {exc}")
    if args.verify or args.output:
        print(json.dumps(summary, indent=2))
    if not all(summary["checks"].values()):
        raise SystemExit("Notebook checks failed or lack recorded observations")
    if not args.verify:
        text = json.dumps(result, indent=2) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as output:
                output.write(text)
        else:
            print(text, end="")


if __name__ == "__main__":
    main()
