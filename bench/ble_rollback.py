"""Exercise guarded VM replacement using the actual BLE image in a disposable QEMU guest."""

import argparse
import asyncio
import json
import shlex
import time
from hashlib import sha256

from bench.ble_usb import boot
from bench.x86_ble import EXAMPLES, Peer, check, check_hidden, panel
from harness import x86_ble as ble
from harness.x86_boot import GLYPHS
from tools import build_x86, x86_media


class LossyPeer(Peer):
    """Lose one reply after all fragments have been delivered."""
    lose = None

    async def transfer(self, packet):
        if packet[4] == self.lose:
            self.drop = True
            self.lose = None
        return await super().transfer(packet)


def heading(capture, label):
    _, pixel = panel(capture(), full=True)
    for i, letter in enumerate(label):
        rows = tuple(sum((pixel(8 + i * 6 + x, 4 + y) == b"\x61\xdd\xeb") << (4 - x)
                         for x in range(5)) for y in range(7))
        if letter == " " and not any(rows):
            continue
        if GLYPHS.get(rows) != letter:
            return False
    return True


async def rejected(command, message):
    try:
        await command
    except ValueError as exc:
        check(message in str(exc), f"Unexpected failure, expected {message!r}")
    else:
        raise ValueError(f"Expected {message!r}")


async def exercise(peer, key, capture, press):
    op = ble.Operator(peer, key)
    check((await op.program()).digest == sha256(b"").digest(), "Expected empty slot")
    original = ble.assemble("set r0 41\nset r5 1\nyield\nadd r0 r5\nhalt")
    prior = sha256(original).digest()
    await op.install(original)
    await op.write(0, b"L")
    await op.write(65535, b"R")
    await op.request(ble.RUN)
    results = []

    async def restored(case, outcome):
        info = await op.program()
        check(info == ble.Program(False, outcome, prior), f"{case} lost the previous version")
        state = op.state
        check((state.state, state.pc, state.value) == ("yielded", 3, 41), "Lost execution state")
        check(await op.read(0, 1) == b"L" and await op.read(65535, 1) == b"R", "Lost RAM")
        results.append(dict(case=case, last_trial=outcome, next=state.next,
                            previous_hash_verified=True, pc=state.pc, r0=state.value, ram_edges_preserved=True))

    async def begin(code):
        await op.stage(code)
        return await op.request(ble.TRY, data=sha256(code).digest())

    # Accept a full prefix, then disconnect mid-APPEND.
    pending = await op.request(ble.BEGIN, data=original)
    append = ble.encode(key, pending.next, ble.APPEND, len(original), bytes(128))
    first, second = list(ble.fragments(append))[:2]
    check(peer.radio.att(b"\x12\x09\0" + first) == b"\x13", "First fragment")
    await peer.reconnect()
    check(peer.radio.att(b"\x12\x09\0" + second)[0] == 1, "Continuation survived reconnect")
    check((await op.request()).staged == len(original) and op.state.next == pending.next, "Changed prefix")
    await restored("interrupted append", "none")
    corrupt = sha256(original + bytes(128)).digest()
    await rejected(op.request(ble.TRY, data=corrupt), "rejected")
    await restored("wrong digest", "none")
    await rejected(begin(bytes.fromhex("09 00 ff ff")), "rejected")
    await restored("invalid branch", "none")

    # Every runnable candidate attempts to change both ends of its RAM.
    prefix = "set r0 99\nstore r0 r1 0\nstore r0 r1 65535\n"
    for tail, reason in (("spin: jnz r0 spin", "fuel"), ("set r0 0", "fault"), ("putc r0", "early I/O")):
        await begin(ble.assemble(prefix + tail))
        await restored(tail, reason)
    good = ble.assemble(prefix + "yield\nhalt")
    await rejected(op.replace(good, 100), "Startup check failed")
    await restored("wrong startup result", "aborted")
    peer.lose = ble.TRY
    await rejected(op.replace(good, 99), "No pending candidate")
    check(op.retries == 1, "Missing lost TRY reply")
    await restored("disconnect after TRY", "link down")
    await begin(good)
    check((await op.program()).pending, "Missing candidate before disconnect")
    await op.attest()
    proof = op._proof
    await peer.reconnect()
    await rejected(op.request(ble.CONFIRM, data=proof), "rejected")
    await restored("disconnect before CONFIRM", "link down")

    # Let the guest timer expire without any operator traffic. The header
    # must change independently of the next status request.
    start = time.monotonic()
    await begin(good)
    check(heading(capture, "RAM TRIAL"), "No trial heading")
    press("shift", "a")
    press("1")
    check(panel(capture())[0](268, 186, 2) == "A1", "Keyboard unavailable during trial")
    while not heading(capture, "OPERATOR"):
        check(time.monotonic() - start < 12, "Trial failed to expire")
        time.sleep(0.05)
    elapsed = round(time.monotonic() - start, 3)
    await restored("idle without confirmation", "timeout")

    await begin(good)
    check((await op.program()).pending, "Missing pending state")
    press("f2")
    peer.radio.wait(lambda: peer.radio.advertising, 5)
    new = bytes.fromhex(panel(capture())[0](0, 134, 32))
    check(new != key, "F2 did not rotate the key")
    peer.connect()
    check(not await peer.transfer(ble.encode(key, 1, ble.WRITE, 0, b"x")), "Old key accepted")
    observations = []

    class ObservedOperator(ble.Operator):
        async def attest(self):
            reply = await super().attest()
            observer = ble.Operator(peer, new)
            check(await observer.program() == ble.program_info(reply.data), "Candidate changed")
            check(observer.state.next == reply.next and observer.state.receipt == reply.receipt,
                  "Status changed the attestation receipt")
            observations.append(reply.next)
            return reply

    op = ObservedOperator(peer, new)
    await restored("F2 during trial", "rekey")
    check_hidden(capture())
    check((await op.request(ble.RUN)).value == 42, "Could not resume original registers")

    # One BEGIN, TRY, ATTEST and CONFIRM. Replay consumes no extra number.
    await op.write(32, bytes([7, 13, 29, 42, 0]))
    before = op.state.next
    peer.lose = ble.CONFIRM
    first = await ble.command(op, f"replace {shlex.quote(str(EXAMPLES / 'sum.seed'))} 91")
    confirmed = op.state.next
    check(op.retries == 1 and confirmed == before + 4, "Confirmation recovery")
    check(await op.read(36, 1) == bytes([91]), "First commit lost RAM update")
    second = await ble.command(op, f"replace {shlex.quote(str(EXAMPLES / 'ready.seed'))} 42")
    check(observations == [confirmed - 1, op.state.next - 1], "Missing independent observations")
    await peer.reconnect()
    op = ble.Operator(peer, new)
    check(await op.program() == second and await op.read(36, 1) == bytes([91]), "Lost committed state")
    check((await op.request(ble.RUN)).state == "waiting", "Program input unavailable")
    press("shift", "b")
    final = await op.request()
    check(final.state == "halted" and final.value == 66, "Key did not reach confirmed program")
    check(panel(capture())[0](268, 186, 3) == "A1B", "Missing local echo")
    return dict(original_sha256=prior.hex(), cases=results, idle_expiry_seconds=elapsed,
                prior_resumed_r0=42, old_key_rejected=True, local_pad_during_trial=True,
                lost_confirm_recovered=True, next_at_independent_observations=observations,
                next_across_first_replacement=[before, confirmed],
                confirmed_sha256=[first.digest.hex(), second.digest.hex()],
                fresh_operator_verified=True, ram_after_both=91, program_echo=True, final_next=final.next)


def simulated(accel):
    image = build_x86.verified_image(ble=True)
    with boot(accel, image) as (radio, capture, press):
        peer = LossyPeer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        report = asyncio.run(exercise(peer, key, capture, press))
        return dict(accel=accel, physical=False, connections=peer.connections,
                    efi_sha256=sha256(x86_media._read_loader(image)).hexdigest(), **report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    print(json.dumps(simulated(parser.parse_args().accel), indent=2))
