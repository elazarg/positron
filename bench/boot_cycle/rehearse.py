"""Two disposable USB images, one ACPI reset path, no host devices."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from bench import touch_startup, wifi_board
from bench.boot_cycle import media, operator, physical
from bench.cockpit_witness import reader
from bench.x86_ble import check
from tools import live_x86, touch_observer
from tools.boot_cycle import build, release

STATS = (
    "wr_operations",
    "wr_bytes",
    "failed_wr_operations",
    "invalid_wr_operations",
    "unmap_operations",
    "failed_unmap_operations",
    "invalid_unmap_operations",
)
BASE, CANDIDATE = release.BASE, release.TARGET


def check_label(screen, version=None):
    expected = "RUNTIME  " + (version or release.version(CANDIDATE)).upper()
    actual = reader(screen)(
        610 - len(expected) * 6, 72, len(expected), bytes.fromhex("69e2f4")
    )
    check(actual == expected, f"Unexpected dashboard label {actual!r}")


def stats(radio):
    rows = {d["device"]: d["stats"] for d in radio.monitor.execute("query-blockstats")}
    drive = rows["internal"]
    check(
        all(not drive[k] for k in STATS), "Attempted a write or discard on virtual NVMe"
    )
    return rows["stick"]["wr_bytes"], drive["rd_bytes"]


def unchanged_except(before, after, start, size):
    check(
        len(before) == len(after)
        and before[:start] == after[:start]
        and before[start + size :] == after[start + size :],
        "Unexpected USB write outside update file",
    )


def verify_record(arena, image, key, sequence, slot, role):
    header = build.record(key, image, sequence, slot, role).ljust(512, b"\0")
    head = 512 * (1 + slot)
    start = build.payload(slot)
    check(
        arena[head : head + 512] == header
        and arena[start : start + len(image)] == image,
        "Published file did not match the independently built image",
    )


class Interrupted(Exception):
    pass


async def negative(op, key, radio, usb, start, base, candidate):
    original = usb.read_bytes()
    result = {}
    for code in (41, 45):
        async with operator.maintenance(op, key) as job:
            h = bytearray(build.record(key, candidate, 1, 0, build.TRIAL))
            if code == 41:
                h[56] ^= 1
            for i in range(0, len(h), 128):
                await job.send(operator.SIGNED_HEADER, h[i : i + 128])
            if code == 45:
                # Intentionally omit the patch. The RAM digest must fail.
                await job.send(operator.COMMIT)
            record = await job.status(strict=False)
            check(
                record["fault"] == code and record["writes"] == 0,
                "Bad input was accepted",
            )
        check(usb.read_bytes() == original, "Bad input changed a disk")
    result.update(bad_signature_no_writes=True, bad_digest_no_writes=True)

    for phase in (operator.WRITING, operator.READING):

        async def cut(current, stop=phase):
            if current == stop:
                radio.disconnect()
                op.transport.connect()
                raise Interrupted

        try:
            async with operator.maintenance(op, key) as job:
                await job.publish(base, candidate, progress=cut)
            raise AssertionError("Missed transfer interruption")
        except Interrupted:
            pass
        check(
            (await wifi_board.ready(op))["receiver"] == BASE,
            "Dashboard lost on interrupted update",
        )
        latest = usb.read_bytes()
        begin = start + build.payload(0)
        unchanged_except(original, latest, begin, len(candidate))
        if phase == operator.WRITING:
            check(
                latest != original
                and latest[begin : begin + len(candidate)] != candidate,
                "Did not interrupt a partially written image",
            )
        else:
            check(
                latest[begin : begin + len(candidate)] == candidate,
                "Readback did not start",
            )
        result[
            "lost_link_during_" + ("write" if phase == operator.WRITING else "readback")
        ] = True
    stats(radio)
    return result


async def exercise(accel, key, base, candidate, *, files=None, revision=None):
    public = live_x86.public(key)
    seal = build.marker(public, bytes(range(32)))
    manager = build.selector(base, public, seal)
    raw, start = media.image(manager, base, public, build.blank(seal), files=files)
    with media.guest(accel, raw, files=files, revision=revision) as (
        radio,
        capture,
        _press,
        usb,
        internal,
    ):
        original = internal.read_bytes()
        drives = {
            row["device"]: row["inserted"]["ro"]
            for row in radio.monitor.execute("query-block")
            if row["device"] in ("stick", "internal")
        }
        check(
            drives == {"stick": False, "internal": False},
            "Expected two writable test drives",
        )
        history = []
        receipts = []
        expected_boot = None
        reads = 0
        retries = 0

        async def up(receiver, sequence, kind, reset):
            nonlocal reads
            radio.wait(lambda: radio.advertising, 60)
            await asyncio.sleep(0.75)
            if receiver == CANDIDATE:
                check_label(capture())
            op = await touch_startup.connect(radio, receiver)
            prior = await wifi_board.ready(op)
            check(
                prior["receiver"] == receiver and prior["generation"] == 13,
                "Dashboard not live",
            )
            # Drain the queued QMP events through the stats reply.
            writes, reads = stats(radio)
            events = [
                e["data"] for e in radio.monitor.events() if e["event"] == "RESET"
            ]
            if reset:
                check(
                    any(
                        e.get("guest") and e.get("reason") == "guest-reset"
                        for e in events
                    ),
                    f"No guest-initiated reboot in {events}",
                )
            async with operator.maintenance(op, key) as job:
                state = await job.status()
                if expected_boot is not None:
                    physical.check_return(state, expected_boot)
                check(
                    state["kind"] == kind
                    and state["sequence"] == sequence
                    and not state["reboot_blocked"]
                    and not state["selected"]
                    and state["sha256"]
                    == build.digest(candidate if receiver == CANDIDATE else base).hex(),
                    f"Unexpected selected USB image {state}",
                )
            check(
                stats(radio) == (writes, reads), "Inspection wrote the USB or read NVMe"
            )
            history.append(
                {
                    "receiver": receiver,
                    "kind": kind,
                    "sequence": sequence,
                    "slot": state["slot"],
                    "guest_reset": reset,
                    "inspection_writes": 0,
                    "version": release.version(receiver),
                    "version_seen_in_pixels": receiver == CANDIDATE,
                }
            )
            return op

        async def change(op, source, target, slot, seq, kind, *, restart=True):
            nonlocal retries, expected_boot
            before = usb.read_bytes()
            async with operator.maintenance(op, key) as job:
                if kind:
                    result = await job.publish(
                        source, target, confirm=kind == build.KEEP
                    )
                    after = usb.read_bytes()
                    arena = after[start : start + build.FILE_SIZE]
                    verify_record(arena, target, key, seq, slot, kind)
                    expected = bytearray(before)
                    head = start + 512 * (1 + slot)
                    expected[head : head + 512] = after[head : head + 512]
                    if kind == build.TRIAL:
                        pos = start + build.payload(slot)
                        expected[pos : pos + len(target)] = target
                    check(expected == after, "Non-target bytes changed")
                    receipts.append(
                        {
                            k: result[k]
                            for k in (
                                "writes",
                                "syncs",
                                "done",
                                "changed_bytes_sent",
                                "target",
                                "incoming",
                            )
                        }
                        | {"kind": kind}
                    )
                predicted = await job.next_boot(base)
                if kind:
                    check(
                        predicted
                        == {
                            "slot": slot,
                            "sequence": seq,
                            "kind": kind,
                            "sha256": build.digest(target).hex(),
                        },
                        "Wrong USB boot prediction",
                    )
                check(stats(radio)[1] == reads, "NVMe read during maintenance")
                if not restart:
                    return
                expected_boot = predicted
                state = await job.select()
                check(
                    state["method"] == 2 and state["selected"] == 1,
                    "Missing verified one-shot boot selection",
                )
                history[-1]["usb_next_verified"] = True
                await job.reboot()
            retries += op.retries

        op = await up(BASE, 0, 0, False)
        faults = await negative(op, key, radio, usb, start, base, candidate)
        async with operator.maintenance(op, key) as job:
            await job.select()
            await job.reboot()
            radio.disconnect()
            op.transport.connect()
        await asyncio.sleep(1.5)
        check(
            (await wifi_board.ready(op))["receiver"] == BASE,
            "Lost dashboard on cancellation",
        )
        stats(radio)
        check(
            not any(e["event"] == "RESET" for e in radio.monitor.events()),
            "RESET after disconnect",
        )
        faults["disconnect_cancelled_restart"] = True
        await change(op, base, candidate, 0, 1, build.TRIAL)
        op = await up(CANDIDATE, 1, build.TRIAL, True)
        # No confirmation. The next boot must be the original dashboard.
        await change(op, None, None, None, None, None)
        op = await up(BASE, 0, 0, True)
        await change(op, base, candidate, 0, 1, build.TRIAL)
        op = await up(CANDIDATE, 1, build.TRIAL, True)
        await change(op, candidate, candidate, 0, 1, build.KEEP)
        op = await up(CANDIDATE, 1, build.KEEP, True)
        # A second update uses B. Withhold confirmation and require fallback
        # to A, not the older base copy.
        await change(op, candidate, base, 1, 2, build.TRIAL)
        op = await up(BASE, 2, build.TRIAL, True)
        await change(op, None, None, None, None, None)
        op = await up(CANDIDATE, 1, build.KEEP, True)
        latest = usb.read_bytes()
        verify_record(
            latest[start : start + build.FILE_SIZE], candidate, key, 1, 0, build.KEEP
        )
        check(
            latest[start + 1024 : start + 1536] == bytes(512),
            "Trial header survived reboot",
        )
        # A fully confirmed B can immediately stage another change, even
        # though the selector's immutable boot record still says trial.
        await change(op, candidate, base, 1, 2, build.TRIAL)
        op = await up(BASE, 2, build.TRIAL, True)
        await change(op, base, base, 1, 2, build.KEEP, restart=False)
        await change(op, base, candidate, 0, 3, build.TRIAL)
        check(
            receipts[-1]["syncs"] == 4, "Existing slot A was not retired before reuse"
        )
        op = await up(CANDIDATE, 3, build.TRIAL, True)
        await change(op, candidate, candidate, 0, 3, build.KEEP)
        op = await up(CANDIDATE, 3, build.KEEP, True)
        latest = usb.read_bytes()
        arena = latest[start : start + build.FILE_SIZE]
        verify_record(arena, candidate, key, 3, 0, build.KEEP)
        verify_record(arena, base, key, 2, 1, build.KEEP)
        check(
            latest[start + build.FILE_SIZE :] == raw[start + build.FILE_SIZE :],
            "Trailing data changed",
        )
        check(internal.read_bytes() == original, "Internal disk changed")
        check(reads > 0, "Firmware never saw internal disk")
        stats(radio)
        return {
            "accelerator": accel,
            "boots": history,
            "updates": receipts,
            "controls": faults,
            "nvme_read_bytes": reads,
            "nvme_read_bytes_during_maintenance": 0,
            "nvme_write_or_discard_attempts": 0,
            "nvme_identical": True,
            "retries": retries + op.retries,
            "service": job_metadata(key),
        }


def job_metadata(key):
    prior = {"receiver": BASE, "generation": 13, "digest": touch_observer.DESKTOP_SHA}
    data, meta = operator.program(prior, key)
    return meta | {"bytes": len(data)}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=["kvm", "tcg"], default="kvm")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        key = Path(d) / "guest.pem"
        live_x86.generate(key)
        base, _ = build.desktop(key, BASE)
        candidate, _ = build.desktop(key, CANDIDATE)
        from tools import x86_ble_kit

        firmware = x86_ble_kit.inputs(Path("/lib/firmware/intel"))
        print(
            json.dumps(
                await exercise(
                    args.accel, key, base, candidate, files=firmware, revision=16
                ),
                indent=2,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
