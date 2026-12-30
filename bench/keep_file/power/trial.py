"""Observe the guest sync before either its reply or the QEMU shutdown flush."""

from dataclasses import asdict
from unittest.mock import patch

from bench.boot_cycle import rehearse as boot
from bench.dev_cycle import rehearse
from bench.keep_file import build, reader
from bench.keep_file.trial import audit, digest, edit, first_save, order, traffic
from bench.keep_media import witness as screen
from bench.keep_media.finish import DIRTY, STOPPED, event, unchanged
from bench.keep_media.fixture import fixture
from bench.keep_media.witness import check, visible
from bench.keep_radio.trial import consumed

CASES = ("power", "changed", "error", "postread")
PROMPT = "Sync USB and power off?    P  Power off    Esc  Cancel"
NO_SAVE = "Need a checked draft and revision    /    Esc  Back to editor"
STOP = "USB not confirmed    /    Session in RAM    /    No power off"


def refusal(vm, disk):
    index = len(disk.log)
    vm.press("f10")
    visible(vm, screen.AVAIL, checkpoint=NO_SAVE)
    vm.press("p", "x", "f10")
    visible(vm, screen.AVAIL, "x", checkpoint=DIRTY)
    vm.press("p", "backspace")
    visible(vm, screen.AVAIL, cursor=0)
    unchanged(vm, disk, index)


def confirm(vm, disk, state, text, cursor, checkpoint, folder=None, *, prompt=PROMPT):
    index = len(disk.log)
    vm.press("f10")
    visible(vm, state, text, checkpoint=prompt, cursor=cursor)
    if folder:
        vm.save(folder / "menu.png")
    vm.press("esc")
    visible(vm, state, text, checkpoint=checkpoint, cursor=cursor)
    vm.press("f10")
    visible(vm, state, text, checkpoint=prompt, cursor=cursor)
    unchanged(vm, disk, index)


def stopped(vm, disk, folder, draft, cursor, *, retry=None, stop=STOP):
    visible(vm, STOPPED, draft, cursor=cursor, checkpoint=retry or stop, timeout=25)
    index = len(disk.log)
    check_key = () if retry else ("f5",)
    vm.press("end", "x", "esc", "d", "f2", "f3", "f4", *check_key, "f10", "f6")
    draft += "xd"
    visible(
        vm,
        STOPPED,
        draft,
        cursor=len(draft),
        checkpoint=retry or stop,
        report=screen.COUNT
        + f"    {len(draft)} characters / 1 line    Checked locally (extended)",
    )
    unchanged(vm, disk, index)
    if folder:
        vm.save(folder / "stopped.png")


def readback(ops, start, size=build.SIZE):
    """Which file sectors were actually read during this phase?"""
    seen = set()
    for r in ops:
        if r["event"] == "read" and r["result"] == "ok":
            at = r["offset"]
            seen.update(range(max(at, start), min(at + r["length"], start + size), 512))
    return len(seen) * 512


def power(
    vm,
    disk,
    stick,
    start,
    original,
    live,
    case,
    folder=None,
    *,
    draft="sunrise",
    cursor=3,
):
    check(
        case in CASES and stick.read_bytes() == original != live, "Need a volatile save"
    )
    original_read, original_flush = disk.read, disk.flush
    samples = []
    raw_path = False
    changed = False

    def read(at, length):
        nonlocal raw_path, changed
        data = original_read(at, length)
        if at == 0:
            raw_path = True
        if case == "changed" and raw_path and at <= start < at + length:
            # The raw view disagrees with the full file read on the EFI handle.
            data = bytearray(data)
            data[start - at] ^= 1
            changed = True
        return bytes(data)

    def flush():
        if samples:
            return original_flush()
        # The NBD server cannot acknowledge this flush until this call returns.
        before = digest(stick.read_bytes())
        try:
            original_flush()
        finally:
            samples.append(
                {"before": before, "before_reply": digest(stick.read_bytes())}
            )
        if case == "postread":
            disk.arm([{"op": "read", "index": 0, "action": "error"}])

    if case == "error":
        disk.arm([{"op": "flush", "index": 0, "action": "error"}])
    index = len(disk.log)
    with patch.object(disk, "read", read), patch.object(disk, "flush", flush):
        vm.press("p")
        result = None
        if case == "power":
            result = event(vm, "SHUTDOWN")
            check(vm.qmp.status()["status"] == "shutdown", "No shutdown")
        else:
            stopped(vm, disk, folder, draft, cursor)
    trace = disk.log[index:]
    check(raw_path and changed == (case == "changed"), "Wrong USB path or fault")
    check(not any(op["event"] == "write" for op in trace), "Block write during handoff")
    flushes = [i for i, op in enumerate(trace) if op["event"] == "flush"]
    results = [trace[i]["result"] for i in flushes]
    first = flushes[0] if flushes else len(trace)
    end = flushes[1] if len(flushes) > 1 else len(trace)
    post = trace[first + 1 : end]
    check(readback(trace[:first], start) == build.SIZE, "Incomplete first comparison")
    reads_after = readback(post, start)
    errors = [op["event"] for op in trace if op.get("result", "ok") != "ok"]
    check(
        errors == {"postread": ["read"], "error": ["flush"]}.get(case, []),
        "Unexpected errors",
    )
    applied = case in ("power", "postread")
    expected = live if applied else original
    check(stick.read_bytes() == expected, "Unexpected backing file")
    if case == "changed":
        check(not samples and not flushes, "Flushed a different notebook")
    else:
        check(
            samples == [{"before": digest(original), "before_reply": digest(expected)}],
            "Wrong medium before USB reply",
        )
        if case == "power":
            check(
                results in (["ok"], ["ok", "ok"]) and reads_after == build.SIZE,
                "No second comparison",
            )
        else:
            check(len(flushes) == 1 and not reads_after, "Retried after an error")
    return {
        "guest_event": result,
        "first_sync": samples[0] if samples else None,
        "flush_replies": results,
        "read_errors": errors.count("read"),
        "raw_mismatch": changed,
        "read_requests": sum(op["event"] == "read" for op in trace),
        "notebook_read_after_sync": reads_after,
        "handoff_writes": 0,
        "cancel_io": 0,
        "still_editable": None if result else draft + "xd",
    }


def cut(disk, stick, live, original, case):
    """Discard volatile writes before QEMU teardown gets a chance to flush them."""
    check(disk.read(0, len(live)) == live, "Terminal check modified the logical disk")
    at = len(disk.log)
    lost = disk.lose_cache()
    durable = stick.read_bytes()
    applied = case in ("power", "postread")
    check(
        durable == (live if applied else original) and bool(lost["bytes"]) != applied,
        "Unexpected persistence",
    )
    return (
        at,
        durable,
        {
            "lost_bytes": lost["bytes"],
            "lost_writes": lost["writes"],
            "durable": digest(durable),
        },
    )


def detached(backend, at, stick, durable):
    check(backend.wait_disconnected(8), "USB server still in use")
    check(
        stick.read_bytes() == durable
        and not any(r["event"] == "write" for r in backend.disk.log[at:]),
        "Disk changed after cut",
    )


def session(app, raw, case):
    with fixture(raw) as backend:
        disk = backend.disk
        with (
            app.machine(raw, backend=backend, no_shutdown=True) as env,
            rehearse.live_radio(env[0]),
        ):
            radio, _, vm, stick, row = env
            label = visible(vm, screen.AVAIL, timeout=45)
            prior = order(radio, raw)
            check(prior["next"] is None, "Unexpected BootNext")
            opened = disk.read(0, len(raw))
            consumed(raw, opened, app.at)
            before = boot.stats(radio)[1]
            refusal(vm, disk)
            edit(vm, None)
            live = disk.read(0, len(raw))
            note = first_save(app.notebook(raw), label)
            audit(opened, live, app.start, note)
            final = boot.stats(radio)
            check(final[1] == before, "Read an internal disk")
            confirm(
                vm,
                disk,
                screen.EARLIER,
                "sunrise",
                3,
                screen.SAVED,
                app.out if case == "power" else None,
            )
            ops = traffic(disk.log)
            endpoint = power(
                vm,
                disk,
                stick,
                app.start,
                raw,
                live,
                case,
                app.out if case == "error" else None,
            )
            check(
                not radio.advertising
                and boot.stats(radio) == final
                and order(radio, raw) == prior,
                "Unexpected radio, disk or boot order change",
            )
            at, durable, loss = cut(disk, stick, live, raw, case)
        detached(backend, at, stick, durable)
    row.update(
        case=case,
        writer=label,
        live=digest(live),
        prior_io=ops,
        editor_internal_reads=0,
        order_unchanged=True,
        unready_io=0,
        cold=asdict(reader.recover(app.notebook(durable), app.identity, app.binding)),
        trial_pending=any(durable[app.at + 512 : app.at + 1024]),
        **loss,
        **endpoint,
    )
    return row, durable
