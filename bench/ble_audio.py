"""Test F3 through QEMU's PC speaker and a modeled BLE peer, with a disposable secret."""

import argparse
import asyncio
import json
import re
import secrets
import time
from hashlib import sha256

from bench.ble_usb import boot
from bench.x86_ble import Peer, check, check_hidden, panel
from harness import x86_ble as ble
from tools import build_x86, x86_media


def synthesize(trace, restarts):
    """Model the PIT fundamental. QEMU's 32 kHz speaker cannot emit these notes."""
    import numpy as np

    check(trace.count("pit_ioport_write [0x3] <- 0xb6") == restarts, "Unexpected mode writes")
    pairs = re.findall(r"pit_ioport_write \[0x2\] <- (0x[0-9a-f]+)", trace)
    gates = re.findall(r"pcspk_io_write \[0x61\] <- (0x[0-9a-f]+)", trace)
    check([int(x, 16) & 2 for x in gates] == [2, 0], "Expected one gated frame")
    check(len(pairs) == 208, "Expected 104 PIT notes")
    counts = [int(a, 16) + 256 * int(b, 16) for a, b in zip(pairs[::2], pairs[1::2])]
    check(set(counts) == {56, 57, 58, 59}, "Unexpected ultrasonic carrier")
    # Delayed start, 0.6% longer symbols and additive Gaussian noise.
    freq = np.repeat(1193182 / np.array(counts), 1932)
    samples = np.pad(4000 * np.sin(2 * np.pi * np.cumsum(freq) / 48000), (12017, 0))
    samples += np.random.default_rng(4).normal(0, 2500, len(samples))
    return samples.astype("<i2").tobytes()


def fallback(accel, image):
    cases = (b"", bytes(15), bytes(16), bytes(range(17)))
    for data in cases:
        files = {"AUDIO.KEY": data} if data else {}
        with boot(accel, image, files=files, speaker=True) as (radio, capture, press):
            radio.wait(lambda: radio.advertising, 30)
            press("f3")
            press("f4")
            press("f5")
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
    import numpy as np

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
            start = radio.pit.stat().st_size
            press("f4" if run else "f3")
            press("shift", "a")
            time.sleep(4.4)
            wav = radio.wav.read_bytes()
            if run:
                pcm = np.repeat(np.frombuffer(wav[offset:], dtype="<i2"), 3).tobytes()
            else:
                pcm = synthesize(radio.pit.read_text()[start:], 1)
                start = radio.pit.stat().st_size
                press("f5")
                time.sleep(4.4)
                previous = synthesize(radio.pit.read_text()[start:], 104)
                check(previous == pcm, "F3 and F5 disagree on the challenge or carriers")
                offset = radio.wav.stat().st_size
            check(panel(capture())[0](268, 186, run + 1) == "A" * (run + 1), "Typing failed")
            key = ble.decode_audio(pcm, root)
            check(key == expected, "Did not recover the on-screen session key")
            check(ble.decode_audio(pcm, bytes(16)) is None, "Wrong pairing key matched")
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
        "ultrasonic_mode_writes": {"f3": 1, "f5": 104},
        "f3": "104 QEMU PIT divisors, synthesized fundamental with noise and drift",
        "f4": "QEMU PC speaker, 16 kHz mono PCM upsampled to 48 kHz",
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
