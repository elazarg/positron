"""Test full-screen drawing, keyboard rescue and re-pairing through the actual loader."""

import argparse
import asyncio
import json
import time
from hashlib import sha256

from bench.ble_rollback import heading
from bench.ble_usb import boot
from bench.x86_ble import EXAMPLES, Peer, check, check_hidden, panel
from harness import ble_art, x86_ble as ble
from tools import build_x86, x86_media


def boot_key(capture):
    return bytes.fromhex(panel(capture())[0](0, 134, 32))


async def exercise(peer, capture, press):
    peer.connect()
    key = boot_key(capture)
    op = ble.Operator(peer, key)
    await op.request()
    check_hidden(capture())
    _, pixel = panel(capture())
    for pos, rgb in ble_art.theme().items():
        check(pixel(*pos) == rgb.to_bytes(3, "big"), "Boot drawing mismatch")
    program = ble.assemble((EXAMPLES / "screen.seed").read_text())
    await op.install(program)
    await op.write(1234, b"Q")
    for _ in range(32):
        state = await op.request(ble.RUN)
        if state.state == "waiting":
            break
    check(state.state == "waiting", "No key prompt")
    width, height = state.value & 65535, state.value >> 16
    frame = capture()
    w, h = map(int, frame.split(b"\n", 2)[1].split())
    k = min(w // 544, h // 384)
    check((width, height) == (w // k, h // k - 16), "Wrong screen dimensions")
    _, p = panel(frame, full=True)
    check(heading(capture, "OPERATOR"), "Lost trusted strip")
    check(all(p(x, y) == bytes.fromhex("071521") for y in range(16, 16 + height)
              for x in range(width)), "Incomplete repaint")
    press("a")
    deadline = time.monotonic() + 3
    while True:
        _, p = panel(capture(), full=True)
        if all(p(x, 16) == bytes.fromhex("60e661") for x in range(width)):
            break
        check(time.monotonic() < deadline, "Missing key stripe")
        time.sleep(0.03)

    async def rescue(old):
        press("ctrl", "alt", "delete")
        peer.radio.wait(lambda: peer.radio.advertising, 5)
        check(heading(capture, "LOCAL ONLY"), "No local screen")
        check_hidden(capture())
        press("shift", "b")
        deadline = time.monotonic() + 3
        while panel(capture())[0](134, 182, 1) != "B":
            check(time.monotonic() < deadline, "No local typing")
            time.sleep(0.03)
        peer.connect()
        part = next(ble.fragments(ble.encode(old, 1, ble.WRITE, 1234, b"X")))
        check(peer.radio.att(b"\x12\x09\0" + part)[0] == 1, "Local screen allowed a command fragment")
        press("f2")
        peer.radio.wait(lambda: peer.radio.advertising, 5)
        new = boot_key(capture)
        check(new != old, "Boot key unchanged")
        peer.connect()
        check(not await peer.transfer(ble.encode(old, 1, ble.WRITE, 1234, b"X")), "Old key accepted")
        restored = ble.Operator(peer, new)
        info = await restored.program()
        check(not info.pending and info.digest == sha256(program).digest(), "Program lost")
        check(await restored.read(1234, 1) == b"Q", "Data changed")
        check_hidden(capture())
        return new, restored

    key, op = await rescue(key)
    check(op.state.state == "yielded", "Input not paused")
    check((await op.request(ble.RUN)).state == "waiting", "Program did not resume")
    press("esc")
    check((await op.request()).state == "yielded", "Escape did not pause")
    candidate = ble.assemble("set r0 1\nstore r0 r1 1234\nyield")
    await op.stage(candidate)
    await op.request(ble.TRY, data=sha256(candidate).digest())
    check((await op.program()).pending, "Expected a trial")
    key, op = await rescue(key)
    check((await op.program()).last_trial == "rekey", "Trial not rolled back")
    return dict(physical=False, framebuffer=[w, h], scale=k, usable=[width, height],
                full_repaint=True, keyboard_stripe=True, local_rescues=2, local_input=True,
                blocked_fragment=True, old_key_rejected=True, program_resumed=True, trial_rolled_back=True)


def simulate(accel):
    image = build_x86.verified_image(ble=True)
    art = ble_art.encode(ble_art.theme())
    with boot(accel, image, files={ble_art.NAME: art}) as (radio, capture, press):
        result = asyncio.run(exercise(Peer(radio), capture, press))
    # A readable first record must still be ignored if the file is invalid.
    dot = ble_art.encode({(0, 0): 0xFFFFFF})
    for bad in (dot + b"x", dot * 8193):
        with boot(accel, image, files={ble_art.NAME: bad}) as (radio, capture, _):
            peer = Peer(radio)
            peer.connect()
            asyncio.run(ble.Operator(peer, boot_key(capture)).request())
            check_hidden(capture())
            check(panel(capture())[1](0, 0) == bytes.fromhex("071521"), "Malformed artwork drawn")
    return dict(accel=accel, efi_sha256=sha256(x86_media._read_loader(image)).hexdigest(),
                startup_bytes=len(art), startup_sha256=sha256(art).hexdigest(),
                invalid_art_ignored=["partial", "oversize"], **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    print(json.dumps(simulate(parser.parse_args().accel), indent=2))
