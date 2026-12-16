"""Cut the sole writer around a RAM write. Recover from the machine and a private journal."""

import argparse
import asyncio
from hashlib import sha256
import json
import multiprocessing
from pathlib import Path
import secrets
import signal
import tempfile

from bench.operator import e0_score
from bench.operator.local_agent import Journal, inspect_journal
from harness import x86_ble as ble
from harness.live.bridge import Bridge, require
from harness.live.program import terminal

# The wide terminal clears 32768..40959 at exit. Its last installed rule
# ends at 38911. Reserve the final 16 bytes only after verifying zeroes.
SCRATCH = 40944
ZERO = bytes(16)
WIDE = terminal(0, 0, wide=True)


async def prompt(op):
    program = await op.program()
    state = op.state
    require(not program.pending and not state.staged and program.digest == WIDE.digest
            and state.state == "waiting" and state.pc == WIDE.key_pc + 1,
            "Expected an idle wide terminal")
    return state


def expected(key, seq, code, data):
    return ble.encode(key, seq, code, SCRATCH, data)[-16:]


async def propose(op, path, initial):
    journal = Journal(path, mode="create")
    state = await prompt(op)
    require(state.next == initial, "Another writer advanced NEXT")
    journal.append("prepare", initial=initial, program=WIDE.digest.hex(), address=SCRATCH)
    require(await op.read(SCRATCH, 16) == ZERO, "Scratch space occupied")
    marker = b"P" + secrets.token_bytes(15)
    journal.append("intent", number=op.state.next, marker=marker.hex())
    await op.write(SCRATCH, marker)
    raise RuntimeError("Expected a forced interruption")


async def reconcile(op, path):
    """No replay of the uncertain write. Only a proven effect permits cleanup."""
    journal = Journal(path, mode="resume")
    rows = journal.records
    require([r["kind"] for r in rows] == ["prepare", "intent", "cut"], "Wrong journal phase")
    prepare, intent, _ = rows
    seq = intent["number"]
    marker = bytes.fromhex(intent["marker"])
    require(prepare["program"] == WIDE.digest.hex() and prepare["address"] == SCRATCH
            and prepare["initial"] + 1 == seq and len(marker) == 16 and marker != ZERO,
            "Unexpected intent")
    state = await prompt(op)
    if state.next == seq and state.receipt == expected(op.key, seq - 1, ble.READ, b"\x10"):
        applied = False
    elif state.next == seq + 1 and state.receipt == expected(op.key, seq, ble.WRITE, marker):
        applied = True
    else:
        raise ValueError("Unknown effect or competing writer")
    journal.append("receipt", next=state.next, applied=applied)
    require(await op.read(SCRATCH, 16) == (marker if applied else ZERO), "Readback mismatch")
    journal.append("readback", matches=True)
    if applied:
        journal.append("restore_intent", number=op.state.next)
        await op.write(SCRATCH, ZERO)
        require(await op.read(SCRATCH, 16) == ZERO, "Restore failed")
    final = await prompt(op)
    require(final.next == seq + (4 if applied else 1)
            and final.receipt == expected(op.key, final.next - 1, ble.READ, b"\x10"),
            "Receipt changed after readback")
    journal.append("complete", next=final.next, zero=True)
    return dict(applied=applied, next=final.next, verified_zero=True)


class Channel:
    """Only the parent relay owns a transport. A child has one private pipe."""

    def __init__(self, pipe):
        self.pipe = pipe

    async def transfer(self, packet):
        self.pipe.send_bytes(packet)
        if not self.pipe.poll(20):
            raise TimeoutError()
        return self.pipe.recv_bytes(176)

    async def reconnect(self):
        # Reconciliation belongs to a new writer on transport loss.
        raise ConnectionError()


def writer(pipe, key, path, initial):
    with pipe:
        op = ble.Operator(Channel(pipe), key)
        if initial is None:
            asyncio.run(reconcile(op, path))
        else:
            asyncio.run(propose(op, path, initial))


async def relay(link, key, path, initial, cut):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    worker = context.Process(target=writer, args=(child, key, path, initial))
    worker.start()
    child.close()
    writes = 0
    try:
        while True:
            if not await asyncio.to_thread(parent.poll, 10):
                raise TimeoutError("Unresponsive writer")
            try:
                packet = parent.recv_bytes(535)
            except EOFError:
                break
            write = packet[4] == ble.WRITE
            # The relay limits both workers to this one reversible test.
            require(packet[4] in (ble.SYNC, ble.WRITE, ble.READ), "Unexpected operation")
            if packet[4] != ble.SYNC:
                require(int.from_bytes(packet[5:7], "little") == SCRATCH, "Wrong address")
            if write:
                check = inspect_journal(path)
                require(not writes and check.status == "verified", "Unjournaled write")
                last = check.records[-1]
                require(last["kind"] == ("intent" if initial is not None else "restore_intent"),
                        "Wrong journal order")
                value = bytes.fromhex(last["marker"]) if initial is not None else ZERO
                require(packet == ble.encode(key, last["number"], ble.WRITE, SCRATCH, value),
                        "Write differs from journal")
                if initial is not None and cut == "before":
                    break
                writes += 1
            reply = await link.transfer(packet)
            if write and initial is not None:
                break  # No acknowledgment reaches the outgoing writer.
            parent.send_bytes(reply)
        if initial is not None:
            require(worker.is_alive(), "Writer exited before cut")
            worker.kill()
        worker.join(5)
        require(worker.exitcode == (-signal.SIGKILL if initial is not None else 0),
                "Writer failed")
    finally:
        parent.close()
        if worker.is_alive():
            worker.kill()
            worker.join()
        worker.close()
    return writes


async def exercise(link, key, directory, initial, cut):
    path = directory / "handoff.jsonl"
    first = await relay(link, key, path, initial, cut)
    # No successor can issue work until the old process is reaped and
    # its pipe closed. Keep the cut position out of the successor's inputs.
    Journal(path, mode="resume").append("cut", exitcode=-signal.SIGKILL)
    await link.reconnect()
    second = await relay(link, key, path, None, cut)
    check = inspect_journal(path)
    integrity = e0_score.journal_integrity({"status": check.status})
    require(integrity["outcome"] == "pass" and check.records[-1]["kind"] == "complete",
            "Incomplete journal")
    applied = check.records[3]["applied"]
    require(applied == (cut == "after") and first == second == int(applied),
            "Unexpected dispatch count")
    return dict(cut=cut, initial=initial, next=check.records[-1]["next"],
                disposition="applied" if applied else "not applied", writes=first, restores=second,
                verified_zero=check.records[-1]["zero"], journal=check.status,
                program_sha256=WIDE.digest.hex(), client="unknown")


async def physical(args):
    with ble.key_session(args.key_file) as key:
        link = ble.Bluetooth(None)
        args.directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        try:
            await link.reconnect()
            return dict(physical=True, **await exercise(link, key, args.directory, args.at, args.cut))
        finally:
            await link.close()


async def rehearsal(peer, key, capture, press, cut):
    from bench.ble_live import KEYS, displayed

    bridge = Bridge(ble.Operator(peer, key))
    await bridge.install(wide=True)

    def submit(text):
        for c in text + "\n":
            press(*KEYS.get(c, (c,)))

    submit("6*7")
    require(await bridge.step() == "answered", "Expected a new rule")
    displayed(capture, "T 42", True)
    with tempfile.TemporaryDirectory() as tmp:
        result = await exercise(peer, key, Path(tmp), bridge.op.state.next, cut)
    successor = Bridge(ble.Operator(peer, key))
    await successor.resume(result["next"], wide=True)
    require(successor.workspace.rules == bridge.workspace.rules, "Lost a rule")
    submit("7*8")
    displayed(capture, "P 56", True)
    require(await successor.step() == "ready", "Remote work on installed rule")
    submit("upper ram")
    require(await successor.step() == "answered", "Missing remote result")
    displayed(capture, "T RAM", True)
    return dict(**result, rules_recovered=1, framebuffer=["T 42", "P 56", "T RAM"])


def simulate(accel, cut):
    from bench.ble_usb import boot
    from bench.x86_ble import Peer, panel

    with boot(accel) as (radio, capture, press):
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        return dict(physical=False, accel=accel,
                    **asyncio.run(rehearsal(peer, key, capture, press, cut)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cut", choices=("before", "after"), required=True)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--at", type=int, metavar="NEXT")
    parser.add_argument("--directory", type=Path)
    args = parser.parse_args()
    flags = (args.key_file, args.at, args.directory)
    if any(v is not None for v in flags) and not all(flags):
        parser.error("Physical mode requires a key file, the waiting NEXT and a fresh directory")
    if args.key_file:
        try:
            result = asyncio.run(physical(args))
        except (OSError, EOFError, ValueError, RuntimeError):
            parser.exit(1, "Stopped. Keep the private journal and inspect authenticated state.\n")
    else:
        result = simulate(args.accel, args.cut)
    print(json.dumps(result, indent=2))
