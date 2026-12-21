"""Move from the existing slot B layout to the portable release in a guest."""

from bench import touch_startup as startup
from bench.boot_cycle import media, operator, physical, recovery, rehearse
from bench.x86_ble import check
from tools import live_x86
from tools.boot_cycle import build, release


async def upgrade(accel, key, images, files, dashboard):
    rescue, older, previous, candidate = images
    public = live_x86.public(key)
    seal = build.marker(public, bytes(range(32)))
    selector = build.selector(rescue, public, seal)
    arena = recovery.published(seal, key, older, previous, trial=False)
    raw, start = media.image(selector, rescue, public, arena, files=files)
    history = []
    retries = 0
    with media.guest(accel, raw, files=files, revision=startup.PREDATOR.revision) as (
        radio,
        capture,
        _press,
        usb,
        internal,
    ):
        original = internal.read_bytes()
        expected = None
        # Withhold confirmation once, then repeat and confirm. Require a
        # later, independently selected boot from the confirmed record.
        for receiver, kind, operation in (
            (release.TARGET, build.KEEP, "stage"),
            (release.PORTABLE, build.TRIAL, "skip"),
            (release.TARGET, build.KEEP, "stage"),
            (release.PORTABLE, build.TRIAL, "confirm"),
            (release.PORTABLE, build.KEEP, "inspect"),
        ):
            op = await dashboard(radio, capture, startup.PREDATOR, receiver)
            writes, reads = rehearse.stats(radio)
            resets = [
                e["data"] for e in radio.monitor.events() if e["event"] == "RESET"
            ]
            if history:
                check(
                    any(
                        e.get("guest") and e.get("reason") == "guest-reset"
                        for e in resets
                    ),
                    "No guest-initiated reset",
                )
            before = usb.read_bytes()
            slot = int(receiver == release.TARGET)
            current = previous if slot else candidate
            async with operator.maintenance(op, key) as job:
                state = await job.status()
                if expected:
                    physical.check_return(state, expected)
                check(
                    state["slot"] == slot
                    and state["sequence"] == 3 - slot
                    and state["kind"] == kind
                    and state["sha256"] == build.digest(current).hex()
                    and not state["selected"]
                    and not state["reboot_blocked"],
                    "Wrong guest image or return target",
                )
                check(
                    rehearse.stats(radio) == (writes, reads),
                    "Inspection accessed the wrong disk",
                )
                row = {
                    "version": release.version(receiver),
                    "service": job.meta["trial"],
                    "service_header_sha256": job.meta["header_sha256"],
                    "slot": slot,
                    "kind": kind,
                    "operation": operation,
                    "guest_reset": bool(history),
                }
                history.append(row)
                expected_disk = bytearray(before)
                if operation in ("stage", "confirm"):
                    confirm = operation == "confirm"
                    receipt = await job.publish(current, candidate, confirm=confirm)
                    role = build.KEEP if confirm else build.TRIAL
                    after = usb.read_bytes()
                    rehearse.verify_record(
                        after[start : start + build.FILE_SIZE],
                        candidate,
                        key,
                        3,
                        0,
                        role,
                    )
                    expected_disk[start + 512 : start + 1024] = after[
                        start + 512 : start + 1024
                    ]
                    if not confirm:
                        pos = start + build.payload(0)
                        expected_disk[pos : pos + len(candidate)] = candidate
                    row.update(
                        {
                            k: receipt[k]
                            for k in ("done", "writes", "syncs", "changed_bytes_sent")
                        }
                    )
                expected = await job.next_boot(rescue)
                check(usb.read_bytes() == expected_disk, "USB changed outside slot A")
                check(rehearse.stats(radio)[1] == reads, "Read NVMe during maintenance")
                if operation != "inspect":
                    await job.select()
                    await job.reboot()
            retries += op.retries
        final = usb.read_bytes()[start : start + build.FILE_SIZE]
        rehearse.verify_record(final, candidate, key, 3, 0, build.KEEP)
        rehearse.verify_record(final, previous, key, 2, 1, build.KEEP)
        rehearse.stats(radio)
        check(internal.read_bytes() == original, "NVMe changed across upgrade")
    return {
        "boots": history,
        "retries": retries,
        "previous_preserved": True,
        "nvme_unchanged": True,
        "nvme_write_or_discard_attempts": 0,
    }
