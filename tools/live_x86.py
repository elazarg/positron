"""Package a position-independent POSITRON runtime for the live boot ABI."""

import struct
import subprocess
from hashlib import sha256

HEADER = struct.Struct("<8s4I32s")
SIGNATURE = 256
BANK = 32768


def runtime(ld, tmp, generation, *, entry="positron", layout=None):
    # Only the known runtime and its hardware routines participate. Loader,
    # session keys, firmware and Bluetooth device state never cross the link.
    subprocess.run(
        [
            *ld,
            "/subsystem:native",
            f"/entry:{entry}",
            "/nodefaultlib",
            "/machine:x64",
            "/timestamp:0",
            "/out:live.exe",
            "control.c.obj",
            "ports.S.obj",
        ],
        cwd=tmp,
        check=True,
    )
    pe = (tmp / "live.exe").read_bytes()

    def word(at):
        return struct.unpack_from("<I", pe, at)[0]

    offset = word(60)
    opt = offset + 24
    if (
        pe[offset : offset + 4] != b"PE\0\0"
        or word(opt) & 65535 != 0x20B
        or any(pe[opt + 112 : opt + 240])
        or word(opt + 56) > BANK + 4096
    ):
        raise ValueError(
            "Live runtime must fit one bank and have no imports or relocations"
        )
    body = bytearray()
    entry = word(opt + 16) - 4096
    text_end = 0
    for i in range(word(offset + 4) >> 16):
        at = opt + (word(offset + 20) & 65535) + 40 * i
        size, address, count, start = struct.unpack_from("<4I", pe, at + 8)
        index = address - 4096
        if index < len(body) or index + size > BANK or start + count > len(pe):
            raise ValueError("Invalid live image sections")
        if layout is not None:
            name = pe[at : at + 8].rstrip(b"\0").decode("ascii")
            layout[name] = {"offset": index, "bytes": size}
        if index == 0 and pe[at : at + 6] == b".text\0":
            text_end = min(count, size)
        if count:
            body.extend(bytes(index - len(body)))
            body.extend(pe[start : start + min(count, size)])
    if not 0 <= entry < text_end:
        raise ValueError("Unmapped live entry")
    return (
        HEADER.pack(b"POSLIVE1", generation, len(body), entry, 0, sha256(body).digest())
        + body
    )


def generate(key):
    """Create a private signing key once. Never replace an existing key."""
    import os

    key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(
        os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as output:
        subprocess.run(
            [
                "openssl",
                "genpkey",
                "-algorithm",
                "RSA",
                "-pkeyopt",
                "rsa_keygen_bits:2048",
                "-quiet",
            ],
            stdout=output,
            check=True,
        )
        output.flush()
        os.fsync(output.fileno())


def public(key):
    import os
    import stat

    info = key.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("Expected a private signing key owned by this user")
    data = subprocess.check_output(
        ["openssl", "rsa", "-in", str(key), "-noout", "-modulus"], text=True
    )
    modulus = bytes.fromhex(data.strip().removeprefix("Modulus="))
    if len(modulus) != SIGNATURE or modulus[0] < 128 or not modulus[-1] & 1:
        raise ValueError("Expected an RSA-2048 key")
    return modulus


def sign(key, header):
    public(key)
    signature = subprocess.check_output(
        ["openssl", "dgst", "-sha256", "-sign", str(key)], input=header
    )
    if len(signature) != SIGNATURE:
        raise ValueError("Wrong signature size")
    return signature
