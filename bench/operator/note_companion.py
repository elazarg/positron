"""Guest-only notebook companions. Build from the same sources as the USB trials."""

import json
import struct
import time
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from bench import wifi_board as board
from bench import wifi_cache, wifi_join, wifi_programs
from bench.dashboard_preload import refused
from bench.operator import dashboard, note_image, progress
from bench.predator_inventory import compile_trial
from bench.x86_ble import check
from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import render
from tools import touch_observer, usb_programs

MODES = ("counter", "resident", "library")
BENCH = Path(__file__).parents[1]
SOURCES = ("companion.c", "operator/note_preflight.c", "wifi_board.c")


def sources():
    return {name: sha256((BENCH / name).read_bytes()).hexdigest() for name in SOURCES}


@dataclass(frozen=True)
class Program:
    release: bytes
    compact: bytes | None
    lines: int

    @property
    def version(self):
        return int.from_bytes(self.release[8:12], "little")

    @property
    def digest(self):
        return self.release[24:56].hex()

    def record(self):
        return {
            "version": self.version,
            "body_sha256": self.digest,
            "bytes": len(self.release),
            "upload_bytes": len(self.compact or self.release),
            "handoff_lines": self.lines,
        }


def programs(tmp, key, build):
    # Derive the stock programs offline, without identifying this new
    # receiver as a generation 13 target to any live controller.
    stock = json.loads(usb_programs.MANIFEST.read_bytes())
    check(
        build["generation"] == note_image.SHARED
        and build["base"] == stock["receiver"] == touch_observer.PRELOAD_SOURCE
        and build["inputs"]["catalog"] == stock["inputs"]["catalog"]
        and build["inputs"]["firmware"] == stock["inputs"]["firmware"],
        "The old catalog cannot describe this guest",
    )
    baseline = {
        "receiver": stock["receiver"],
        "generation": stock["generation"],
        "digest": stock["runtime_sha256"],
    }
    difference = build["lines"]["total"] - stock["lines"]

    def package(raw, lines, compact):
        release = board.signed(key, raw)
        request = None
        if compact:
            request = usb_programs.compact(release, stock["receiver"])
            check(request, "Missing USB template")
        return Program(release, request, lines + difference)

    work = tmp / "companions"
    work.mkdir(exist_ok=True)
    code, lines = compile_trial(
        work,
        BENCH / "companion.c",
        99,
        dashboard_generation=13,
        wifi_receiver=stock["receiver"],
    )
    result = {"counter": package(code, lines, False)}
    code, lines = compile_trial(
        work,
        BENCH / "operator/note_preflight.c",
        77,
        includes=(BENCH / "wifi_board.c",),
        dashboard_generation=13,
        wifi_receiver=stock["receiver"],
    )
    result["preflight"] = package(code, lines, False)
    for mode in MODES[1:]:
        raw, meta = wifi_programs.loader(mode).build(work, baseline)
        bound, station = wifi_join.bind(raw, None, mode)
        check(station is None, "Expected the non-transmitting guest binding")
        result[mode] = package(bound, meta["handoff_lines"], mode == "resident")

    raw, meta = board.program(work, baseline)
    result["board"] = package(raw, meta["handoff_lines"], True)
    meta, manifest, _, _ = wifi_cache.templates(
        work, (tmp / "firmware").read_bytes(), baseline
    )
    result["cache"] = package(manifest, meta["handoff_lines"], True)
    return result


async def foreground(op, build):
    revision = await touch.active_revision(op)
    check(
        await touch.identify(op) == build["receiver"]
        and revision
        == {
            "generation": note_image.SHARED,
            "digest": build["runtime_sha256"],
            "enabled": 1,
            "trial": 0,
            "staged": 0,
        },
        "Missing confirmed notebook",
    )


async def running(op, program):
    check(
        await touch.active_revision(op)
        == {
            "generation": program.version,
            "digest": program.digest,
            "enabled": 1,
            "trial": board.COMPANION_STATE,
            "staged": 0,
        },
        "Wrong companion",
    )


async def controls(op, build, programs):
    # Keep the ordinary rollback and monotonic generation checks intact.
    # Both of these programs shipped before the notebook.
    result = []
    for name in ("board", "cache"):
        old = programs[name]
        await op.request(ble.PAD_UPDATE, usb_programs.STAGE, old.compact)
        active = await touch.active_revision(op)
        check(active["staged"] == len(old.release), "Incomplete USB stage")
        await refused(op, 65535)
        await op.request(ble.PAD_UPDATE, 65533)
        await foreground(op, build)
        result.append(old.version)
    return result


async def start(op, build, program):
    await foreground(op, build)
    check(await render.keyboard(op) == "dashboard", "Unexpected typing")
    if program.compact:
        await op.request(ble.PAD_UPDATE, usb_programs.STAGE, program.compact)
    else:
        await touch.stage(op, program.release)
    check(await render.keyboard(op) == "dashboard", "Typing started")
    await op.request(ble.PAD_UPDATE, board.COMPANION_START)
    await running(op, program)
    await refused(op, 65534, program.release[24:56])
    await running(op, program)


async def stop(op, build):
    await op.request(ble.PAD_UPDATE, 65533)
    await foreground(op, build)


async def preflight(op, build, program, firmware, seeded):
    """Independent board observation and 47 component checks in a guest."""
    check(
        sha256(firmware).hexdigest() == build["inputs"]["firmware"], "Unexpected input"
    )
    await start(op, build, program)
    survey = dict(
        zip(
            board.FIELDS,
            struct.unpack("<26I", (await op.request(offset=24)).data),
            strict=True,
        )
    )
    check(survey["board"] == 2 and not survey["sampled"], "Expected QEMU with no radio")
    parts = []
    for page in range(25, 37):
        parts.extend(
            digest
            for (digest,) in struct.iter_unpack(
                "32s", (await op.request(offset=page)).data
            )
        )
    whole = (await op.request(offset=37)).data
    await stop(op, build)
    expected = [
        sha256(firmware[i : i + wifi_cache.CHUNK]).digest()
        for i in range(0, len(firmware), wifi_cache.CHUNK)
    ]
    matches = sum(a == b for a, b in zip(parts, expected, strict=True))
    complete = whole == sha256(firmware).digest()
    check(
        len(whole) == 32
        and complete == seeded
        and matches == (wifi_cache.PARTS if seeded else 0),
        "Unexpected firmware cache",
    )
    return {
        "board": survey["board"],
        "matching_blocks": matches,
        "whole_verified": complete,
    }


class Card:
    """One observation. Defer it while typing, never retry an uncertain edit."""

    def __init__(self, op, build, program, event):
        at = time.time()
        self.packet = progress.encode(event, at)
        if (
            event["source"].upper() != "WI-FI"
            or build["generation"] != note_image.SHARED
        ):
            raise ValueError("Expected a notebook Wi-Fi card")
        self.fields = {k: event[k].upper() for k in ("now", "evidence", "state")}
        self.fields["utc"] = time.strftime("%H:%M:%S", time.gmtime(at))
        self.op = op
        self.connection = dashboard.ReceiverCheck.connection(op)
        self.program = program
        self.receiver = build["receiver"]
        self.issued = False

    async def _sample(self):
        if self.connection != dashboard.ReceiverCheck.connection(self.op):
            raise ValueError("Notebook connection changed")
        check(await touch.identify(self.op) == self.receiver, "Different receiver")
        initial = self.op.state
        await running(self.op, self.program)
        state = await dashboard.view(
            self.op,
            note_image.SHARED,
            initial,
            automatic=True,
            compact=True,
            receiver_check=None,
        )
        if self.connection != dashboard.ReceiverCheck.connection(self.op):
            raise ValueError("Notebook connection changed")
        return state

    async def present(self):
        if self.issued:
            raise ValueError("Card already issued")
        self.issued = True
        if await render.keyboard(self.op) != "dashboard":
            self.issued = False
            return None
        retries = self.op.retries
        before = await self._sample()
        return await progress.edit(
            self.op, self.packet, before, self._sample, retries, self.fields
        )
