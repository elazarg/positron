"""Stream signed dashboard updates through the already provisioned operator."""

import asyncio
import struct
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

from bench import wifi_board
from bench.x86_ble import check
from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import mouse, render
from tools import touch_observer
from tools.boot_cycle import build, release

HERE = Path(__file__).parent
VERSION = 86
PROGRAM = "4bb1786f423e72699952027d597402e106c790645a97a103bdc281271063ca24"
PORTABLE_VERSION = 87
PORTABLE_PROGRAM = "a52b6daa5bd9b43f8ecc6d48f865991b77d7f2df3cd4c622ce6146d29652dbfe"
DEVELOPMENT_VERSION = 89
DEVELOPMENT_PROGRAM = "66cfb145a5d6b1c9010d1cb6d59aa59ebefe5f71de618ca7b11f8d688bba4a18"
PROBE = "5d7432bcdfa1d64c5fb9f89bd601331a7b6932e2351851c1499c52814fce90cb"
SIGNED_HEADER, PATCH, COMMIT, REBOOT, CLOSE, SELECT_USB = range(32768, 32774)
READY, RECEIVING, WRITING, READING, FINISHED, RESTARTING, STOPPED, SELECTED = range(
    1, 9
)
FIELDS = [
    "phase",
    "fault",
    "usb",
    "expected_port",
    "disk_blocks",
    "extents",
    "reboot_blocked",
    "slot",
    "sequence",
    "kind",
    "length",
    "seq_a",
    "seq_b",
    "kind_a",
    "kind_b",
    "target",
    "incoming",
    "done",
    "total",
    "writes",
    "syncs",
    "usb_first",
    "selected",
    "method",
]
REASONS = (
    "exact firmware USB option",
    "USB path, boot ID or EFI runtime service unavailable",
    "BootCurrent did not match this boot",
    "firmware entry missing or unavailable at runtime",
    "firmware entry does not select this exact USB boot path",
    "BootNext is already in use or cannot be checked",
    "BootOrder unavailable",
    "No supported ACPI reset register",
)


def program(prior, key, *, inspect_only=False, development=False):
    source = "inspect" if inspect_only else "service"
    version, digest = VERSION, PROGRAM
    if development:
        check(
            not inspect_only and prior["receiver"] == release.TARGET,
            "Development USB needs v0.13.4",
        )
        version, digest = DEVELOPMENT_VERSION, DEVELOPMENT_PROGRAM
    elif inspect_only:
        version, digest = 82, PROBE
    elif prior["receiver"] == touch_observer.PORTABLE_SOURCE:
        version, digest = PORTABLE_VERSION, PORTABLE_PROGRAM
    includes = [HERE / "usb.h", build.ROOT / "format.h"]
    if development:
        includes.append(HERE.parent / "dev_cycle/partition.h")
    if not inspect_only:
        includes.extend(
            HERE / f"{name}.h" for name in ("volume", "slots", "restart", "acpi")
        )
        includes.extend(build.ROOT / f"{name}.h" for name in ("efi", "path"))
        # The signature checker is already in the receiver's line count.
    with tempfile.TemporaryDirectory() as tmp:
        raw, meta = wifi_board.template(
            Path(tmp),
            HERE / f"{source}.c",
            version,
            digest,
            prior=prior,
            includes=includes,
        )
    return wifi_board.signed(key, raw), meta


def patches(base, image):
    """Copy the running EFI in RAM, then send only changed spans."""
    limit = len(image)
    base = base[:limit].ljust(limit, b"\0")
    for i in range(0, limit, 124):
        before, after = base[i : i + 124], image[i : i + 124]
        if before == after:
            continue
        lo, hi = 0, len(after)
        while before[lo] == after[lo]:
            lo += 1
        while before[hi - 1] == after[hi - 1]:
            hi -= 1
        yield struct.pack("<I", i + lo) + after[lo:hi]


class Maintenance:
    def __init__(self, op, key, meta):
        self.op, self.key, self.meta = op, key, meta
        self.restarting = False

    async def status(self, *, strict=True):
        data = (await self.op.request(offset=24)).data
        values = struct.unpack("<24I32s", data)
        row = dict(zip(FIELDS, values[:-1], strict=True))
        row["sha256"] = values[-1].hex()
        if strict and row["fault"]:
            raise RuntimeError(f"USB maintenance stopped at {row}")
        return row

    async def send(self, command, data=b""):
        return await self.op.request(12, command, data)

    async def next_boot(self, rescue):
        """Predict the selector's first choice from authenticated slot records."""
        state = await self.status()
        check(state["phase"] in (READY, FINISHED), "USB task incomplete")
        a, b = state["seq_a"], state["seq_b"]
        if a == b:
            check(a == 0, "Ambiguous USB slot priorities")
            return {
                "slot": 2,
                "sequence": 0,
                "kind": 0,
                "sha256": build.digest(rescue).hex(),
            }
        hashes = struct.unpack("<32s32s", (await self.op.request(offset=25)).data)
        slot = int(b > a)
        kind = state[("kind_a", "kind_b")[slot]]
        check(kind in (build.TRIAL, build.KEEP), "Missing signed boot record")
        return {
            "slot": slot,
            "sequence": max(a, b),
            "kind": kind,
            "sha256": hashes[slot].hex(),
        }

    async def publish(self, current, image, *, confirm=False, progress=None):
        before = await self.status()
        check(
            before["phase"] == READY
            and build.digest(current).hex() == before["sha256"],
            "Need a byte-identical copy of the running image",
        )
        trial = before["kind"] == build.TRIAL
        consumed = trial and before[("kind_a", "kind_b")[before["slot"]]] == 0
        if confirm:
            check(
                consumed and current == image,
                "Expected an unconfirmed running trial",
            )
            seq, slot, kind = before["sequence"], before["slot"], build.KEEP
        else:
            check(
                not consumed and current != image,
                "Need a confirmed boot and a different candidate",
            )
            seq = max(before[k] for k in ("seq_a", "seq_b", "sequence")) + 1
            slot = 1 if before["slot"] == 0 else 0
            kind = build.TRIAL
        header = build.record(self.key, image, seq, slot, kind)
        for i in range(0, len(header), 128):
            await self.send(SIGNED_HEADER, header[i : i + 128])
        check((await self.status())["phase"] == RECEIVING, "Record rejected")
        sent = 0
        if not confirm:
            for data in patches(current, image):
                await self.send(PATCH, data)
                sent += len(data) - 4
        await self.send(COMMIT)
        deadline = time.monotonic() + 120
        last = None
        while True:
            row = await self.status()
            if row["phase"] == FINISHED:
                break
            check(row["phase"] in (WRITING, READING), "Bad update state")
            if last != row["phase"] and progress:
                await progress(row["phase"])
            last = row["phase"]
            if time.monotonic() > deadline:
                raise TimeoutError("No publication receipt")
            await asyncio.sleep(0.075)
        check(
            row["target"] == slot
            and row["incoming"] == seq
            and row["done"] == row["total"] == len(image)
            and row[("kind_a", "kind_b")[slot]] == kind
            and row[("seq_a", "seq_b")[slot]] == seq,
            "Unexpected activation record",
        )
        return {
            **row,
            "changed_bytes_sent": sent,
            "candidate_sha256": build.digest(image).hex(),
        }

    async def select(self):
        state = await self.status()
        check(state["phase"] in (READY, FINISHED), "USB task incomplete")
        if state["reboot_blocked"]:
            raise RuntimeError(REASONS[state["reboot_blocked"]])
        await self.send(SELECT_USB, bytes.fromhex(state["sha256"]))
        selected = await self.status()
        check(
            selected["phase"] == SELECTED and selected["selected"] == 1,
            "USB boot target not verified",
        )
        return selected

    async def reboot(self):
        state = await self.status()
        check(
            state["phase"] == SELECTED and state["selected"] == 1,
            "Select and read back this USB boot first",
        )
        await self.send(REBOOT, bytes.fromhex(state["sha256"]))
        check((await self.status())["phase"] == RESTARTING, "No reboot acknowledgement")
        self.restarting = True


@asynccontextmanager
async def maintenance(op, key, *, development=False):
    prior = await wifi_board.ready(op)
    check(prior["receiver"] in touch_observer.MANAGED_BUILDS, "Need a managed USB boot")
    check(await render.keyboard(op) == "dashboard", "Local typing in progress")
    release, meta = (
        program(prior, key, development=True) if development else program(prior, key)
    )
    task = Maintenance(op, key, meta)
    restore = False
    staged = False
    try:
        for pos in range(0, len(release), ble.UPLOAD):
            staged = True
            await op.request(ble.PAD_UPDATE, pos, release[pos : pos + ble.UPLOAD])
        check(await render.keyboard(op) == "dashboard", "Local typing in progress")
        restore = (await mouse.inspect(op))["phase"] in (1, 2)
        if restore:
            await op.request(12, 13)
            check(not (await mouse.inspect(op))["phase"], "USB mouse slot still busy")
        await op.request(ble.PAD_UPDATE, wifi_board.COMPANION_START)
        state = await touch.active_revision(op)
        check(
            state["trial"] == 2
            and state["generation"] == meta["trial"]
            and state["digest"] == release[24:56].hex(),
            "Wrong maintenance program",
        )
        yield task
    finally:
        if not task.restarting:
            original = sys.exception()
            try:
                # PAUSE may already have run on disconnect. Check ownership
                # even if the link failed during the activation handshake.
                state = await touch.active_revision(op)
                if state["trial"]:
                    check(
                        state["trial"] == 2 and state["digest"] == release[24:56].hex(),
                        "A different program owns the runtime",
                    )
                    await task.send(CLOSE)
                if staged and (state["staged"] or state["trial"]):
                    await op.request(ble.PAD_UPDATE, 65533)
                if restore:
                    await op.request(12, 12)
                check(
                    await wifi_board.ready(op) == prior,
                    "Dashboard changed during USB maintenance",
                )
            except Exception as error:
                if original is None:
                    raise
                original.add_note(f"USB cleanup unverified ({type(error).__name__})")
