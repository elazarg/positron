"""Read two one-boot keys in memory from QEMU. No camera or physical radio."""

import argparse
import asyncio
import ctypes
import json
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np

from bench.ble_usb import boot
from bench.x86_ble import Peer, check, check_hidden, panel
from harness import x86_ble as ble
from tools import build_x86, x86_media


def vectors():
    """Compare the guest encoder to an independent encoder on public inputs."""
    import qrcode
    from qrcode.util import MODE_ALPHA_NUM, QRData

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "qr.so"
        source = build_x86.SOURCE / "ble/qr.c"
        subprocess.run(["cc", "-O2", "-shared", "-fPIC", source, "-o", path], check=True)
        encode = ctypes.CDLL(str(path)).key_qr
        encode.argtypes = ctypes.c_char_p, ctypes.c_void_p
        encode.restype = None
        matrix = ctypes.create_string_buffer(625)
        transform = cv2.getPerspectiveTransform(
            np.float32([[0, 0], [131, 0], [131, 131], [0, 131]]),
            np.float32([[300, 86], [418, 95], [415, 207], [294, 214]]),
        )
        distorted = 0
        for i in range(256):
            key = sha256(bytes([i])).digest()[:16] if i else bytes(range(16))
            encode(key, matrix)
            modules = np.frombuffer(matrix.raw, np.uint8).reshape(25, 25) & 1
            ref = qrcode.QRCode(
                version=2, error_correction=qrcode.constants.ERROR_CORRECT_M, border=0, mask_pattern=0
            )
            ref.add_data(QRData(key.hex().upper(), mode=MODE_ALPHA_NUM))
            ref.make(fit=False)
            check(np.array_equal(modules, ref.get_matrix()), "Reference QR mismatch")
            image = np.pad(255 - 255 * modules, 4, constant_values=255)
            image = image.repeat(4, axis=0).repeat(4, axis=1)
            check(ble.frame_key(image) == key, "Generated QR failed to decode")
            if i % 8 == 0:
                view = cv2.warpPerspective(image, transform, (640, 360))
                view = cv2.GaussianBlur(view, (3, 3), 0.7)
                check(ble.frame_key(view) == key, "Transformed QR failed to decode")
                distorted += 1
    return {"reference_matches": 256, "decoded": 256, "perspective_and_blur": distorted}


def scan(shot):
    image = cv2.imdecode(np.frombuffer(shot, np.uint8), cv2.IMREAD_COLOR)
    key = ble.frame_key(image)
    check(key and key.hex().upper() == panel(shot)[0](0, 134, 32), "QR and digits disagree")
    return key


def trial(accel):
    image = build_x86.verified_image(ble=True)
    with boot(accel, image) as (radio, capture, press):
        peer = Peer(radio)
        peer.connect()
        first = scan(capture())
        asyncio.run(ble.Operator(peer, first).request())
        check_hidden(capture())
        press("f2")
        radio.wait(lambda: radio.advertising, 5)
        second = scan(capture())
        check(first != second, "F2 did not change the QR")
        peer.connect()
        check(not asyncio.run(peer.transfer(ble.encode(first, 1, ble.RUN))), "Old key accepted")
        asyncio.run(ble.Operator(peer, second).request())
        check_hidden(capture())
    return {
        "accel": accel,
        "physical": False,
        "efi_sha256": sha256(x86_media._read_loader(image)).hexdigest(),
        "scans_equal_to_digits": 2,
        "authenticated": 2,
        "cleared_after_auth": 2,
        "old_key_rejected": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument("--vectors", action="store_true", help="also compare public test vectors")
    args = parser.parse_args()
    result = trial(args.accel)
    if args.vectors:
        result["vectors"] = vectors()
    print(json.dumps(result, indent=2))
