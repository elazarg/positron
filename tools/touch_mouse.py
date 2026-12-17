"""Sign a one-shot mouse extension for the measured Predator display image.

The generation 8 body must already exist. This path invokes no compiler.
"""

import struct
from hashlib import sha256
from pathlib import Path

from tools import live_x86, mouse_bytes, touch_observer

# This exact image has a 0x3700..0x4000 gap between read-only data and
# zero-initialized globals. Entry offset zero is required for the call site.
BASE = "ba704bc208e40029de6f8675f71a3c451a59e5580853fb4f4f75a7cd7f50f13e"
VERSION = struct.pack("<III", 0x42534F50, 8, 0x38444E45)


def package(key, base_path):
    file = base_path.read_bytes()
    header = live_x86.HEADER
    magic, gen, size, entry, reserved, digest = header.unpack_from(file)
    body = bytearray(file[header.size :])
    if (
        (magic, gen, size, entry, reserved) != (b"POSLIVE1", 8, len(body), 0, 0)
        or len(body) > 0x3700
        or body.count(VERSION) != 1
        or sha256(body).digest() != digest
        or digest.hex() != BASE
    ):
        raise ValueError("Wrong dashboard binary for this extension")
    code = mouse_bytes.mouse_bytes()
    if not code.startswith(b"MUS1") or len(code) > 0x900:
        raise ValueError("Extension does not fit the signed slot")
    struct.pack_into("<I", body, body.index(VERSION) + 4, 9)
    body.extend(bytes(0x3700 - len(body)))
    body.extend(code)
    digest = sha256(body).digest()
    prefix = header.pack(magic, 9, len(body), entry, 0, digest)
    signed = prefix + live_x86.sign(key, prefix) + body
    return signed, {
        "generation": 9,
        "source": touch_observer.SOURCE,
        "base_sha256": BASE,
        "sha256": digest.hex(),
        "signed_bytes": len(signed),
        "mouse_bytes": len(code),
        "mouse_sha256": sha256(code).hexdigest(),
        "mouse_source_sha256": sha256(
            Path(mouse_bytes.__file__).read_bytes()
        ).hexdigest(),
    }
