"""Test F3 through QEMU's PC speaker and a modeled BLE peer, with a disposable secret."""

import argparse
import asyncio
import json
import secrets
import time
from hashlib import sha256

from bench.ble_usb import boot
from bench.x86_ble import Peer, check, check_hidden, panel
from harness import x86_ble as ble
from tools import build_x86, x86_media


def fallback(accel, image):
    cases = (b"", bytes(15), bytes(16), bytes(range(17)))
    for data in cases:
        files = {"AUDIO.KEY": data} if data else {}
        with boot(accel, image, files=files, speaker=True) as (radio, capture, press):
            radio.wait(lambda: radio.advertising, 30)
            press("f3")
            press("shift", "a")
            read, pixel = panel(capture())
            check(all(pixel(x, y) == b"\x07\x15\x21" for y in range(120, 129)
                      for x in range(396)), "Unexpected F3 label")
            check(read(268, 186, 1) == "A", "F3 consumed local typing")
            key = bytes.fromhex(read(0, 134, 32))
            peer = Peer(radio)
            peer.connect()
            asyncio.run(ble.Operator(peer, key).request())
            check_hidden(capture())
            check(not any(radio.wav.read_bytes()[44:]), "Unpaired guest played a tone")
    return len(cases)


def trial(accel):
    image = build_x86.verified_image(ble=True)
    root = secrets.token_bytes(16)
    with boot(accel, image, files={"AUDIO.KEY": root}, speaker=True) as (radio, capture, press):
        peer = Peer(radio)
        old = None
        offset = 44  # Skip the WAV header. QEMU only finalizes its lengths on shutdown.
        for run in range(2):
            if run:
                press("f2")
            radio.wait(lambda: radio.advertising, 30)
            expected = bytes.fromhex(panel(capture())[0](0, 134, 32))
            press("f3")
            press("shift", "a")
            time.sleep(4.4)
            wav = radio.wav.read_bytes()
            pcm = wav[offset:]
            offset = len(wav)
            check(panel(capture())[0](268, 186, run + 1) == "A" * (run + 1), "Typing failed")
            key = ble.decode_tones(pcm, root)
            check(key == expected, "F3 did not recover the on-screen session key")
            check(ble.decode_tones(pcm, bytes(16)) is None, "Wrong pairing key matched")
            peer.connect()
            if old:
                check(key != old, "F2 repeated the same key")
                stale = ble.encode(old, 1, ble.WRITE, 32, b"x")
                check(not asyncio.run(peer.transfer(stale)), "Stale key accepted")
            state = asyncio.run(ble.Operator(peer, key).request())
            check(state.next == 1 and state.state == "empty", "Expected a fresh session")
            check_hidden(capture())
            old = key
    return {
        "accel": accel,
        "efi_sha256": sha256(x86_media._read_loader(image)).hexdigest(),
        "physical": False,
        "source": "QEMU PC speaker, 16 kHz mono PCM",
        "authenticated_status_reads": 2,
        "wrong_pairing_key_rejected": True,
        "typing_during_playback": True,
        "previous_key_rejected_after_f2": True,
        "unpaired_or_invalid_key_boots": fallback(accel, image),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    print(json.dumps(trial(parser.parse_args().accel), indent=2))
