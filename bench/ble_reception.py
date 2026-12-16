"""Compare two ultrasonic receivers on synthetic frames with one erased note."""

import json
from unittest.mock import patch

from harness import x86_ble as ble


def trial():
    import numpy as np

    root = bytes(range(16))
    gain = np.array([5000, 3500, 1300, 800])
    result = dict(frames=16, original=0, improved=0, wrong_key_rejected=0)
    for i in range(result["frames"]):
        nonce = bytes([i]) + bytes(range(15))
        key = ble.tag(root, b"POS1\x01" + nonce)
        check = ble.tag(root, b"POS1\x02" + nonce)[:4]
        frame = bytes.fromhex("0f4b1e69") + nonce + check + bytes.fromhex("9520")
        notes = np.array([(b >> shift) & 3 for b in frame for shift in (6, 4, 2, 0)])
        hz = 1193182 / (59 - notes)
        waves = np.sin(2 * np.pi * hz[:, None] * np.arange(1920) / 48000)
        signal = waves * gain[notes, None]
        signal[27 + i] = 0
        samples = np.pad(signal.ravel(), (19551, 5000))
        samples += np.random.default_rng(i).normal(0, 2000, len(samples))
        pcm = samples.astype("<i2").tobytes()
        # The original single-bin receiver still runs first on every frame.
        with patch.object(ble, "ultrasonic_packets", return_value=()):
            result["original"] += ble.decode_audio(pcm, root) == key
        result["improved"] += ble.decode_audio(pcm, root) == key
        result["wrong_key_rejected"] += ble.decode_audio(pcm, bytes(16)) is None
    return result


if __name__ == "__main__":
    print(json.dumps(trial(), indent=2))
