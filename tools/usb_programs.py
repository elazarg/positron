"""Read-only, unsigned Wi-Fi program bodies for the dashboard USB image.

Activation still needs an owner signature over the exact final program.
Each body has at most one build-time slot for a public, per-run binding.
"""

import json
import struct
from functools import lru_cache
from hashlib import sha256

from tools import live_x86, touch_observer

STAGE = 65532
HEADER = live_x86.HEADER.size + live_x86.SIGNATURE
# Index the table by generation. Absent entries have size zero.
ENTRY = struct.Struct("<IHHH")  # body offset, size, binding offset and width
MANIFEST = touch_observer.MANIFEST.with_name("dashboard-station.json")
DESKTOP_MANIFEST = MANIFEST.with_name("dashboard-sockets.json")
CATALOGS = {
    **{
        receiver: MANIFEST.with_name(f"managed-{version}.json")
        for receiver, (version, _) in touch_observer.MANAGED_BUILDS.items()
    },
    touch_observer.DESKTOP_SOURCE: DESKTOP_MANIFEST,
    touch_observer.FIRST_DESKTOP_SOURCE: MANIFEST.with_name("dashboard-desktop.json"),
    touch_observer.FIRST_PRELOAD_SOURCE: MANIFEST.with_name("dashboard-preload.json"),
    touch_observer.FIRST_SERVICE_SOURCE: MANIFEST.with_name("dashboard-service.json"),
    touch_observer.PRELOAD_SOURCE: MANIFEST,
}


def templates(tmp, image):
    # Import the controller only when building. No station lookup, pairing,
    # network input or signing keys enter the template build.
    from bench import wifi_beacon as beacon
    from bench import wifi_board as board
    from bench import wifi_cache as cache
    from bench import wifi_guard as guard
    from bench import wifi_join as join
    from bench import wifi_pair as pair
    from bench import wifi_programs as programs
    from bench import wifi_wake as wake

    prior = {
        "generation": 13,
        "digest": touch_observer.GEN13_SHA,
        "receiver": touch_observer.PRELOAD_SOURCE,
    }
    yield board.program(tmp, prior)[0], b""
    yield cache.templates(tmp, image, prior)[1], b""
    yield guard.program(tmp, prior)[0], b""
    yield wake.program(tmp, off=True, prior=prior)[0], b""
    yield pair.program(tmp, prior)[0], pair.MARKER
    for mode in (None, "command"):
        yield programs.receive(mode).build(tmp, prior)[0], b""
    for mode in programs.CONTINUE:
        yield programs.continuation(mode).build(tmp, prior)[0], b""
    # Control and live variants of one template differ only in the binding.
    markers = {
        **dict.fromkeys(join.MODES, join.MARKER),
        **dict.fromkeys(beacon.ROUTER, beacon.MARKER),
        **dict.fromkeys(beacon.DIRECT, beacon.DIRECT_MARKER),
    }
    seen = set()
    for mode in (None, "command", *programs.RUNTIME):
        program = programs.loader(mode, catalog=True)
        # Later trials can use normal uploads until the next USB release.
        if program.version <= 72 and program not in seen:
            yield program.build(tmp, prior)[0], markers.get(mode, b"")
            seen.add(program)


def fixed_digest(header, body, position, width):
    """Identify everything except the final digest, signature and binding."""
    return sha256(header[:24] + body[:position] + body[position + width :]).hexdigest()


def pack(items):
    bodies = bytearray()
    index = {}
    records = {}
    for raw, marker in items:
        header = live_x86.HEADER
        magic, version, size, entry, reserved, digest = header.unpack_from(raw)
        body = raw[header.size :]
        if (
            magic != b"POSLIVE1"
            or not 13 < version < 256
            or version in index
            or reserved
            or not 0 <= entry < size == len(body) <= live_x86.BANK
            or sha256(body).digest() != digest
            or (marker and body.count(marker) != 1)
            or HEADER + len(marker) > 512
        ):
            raise ValueError(f"Invalid USB program {version}")
        position, width = body.index(marker), len(marker)
        index[version] = (len(bodies), size, position, width)
        records[str(version)] = {
            "size": size,
            "position": position,
            "width": width,
            "fixed_sha256": fixed_digest(raw, body, position, width),
        }
        bodies.extend(body)
    table = bytearray((max(index) + 1) * ENTRY.size)
    for version, (offset, size, position, width) in index.items():
        ENTRY.pack_into(
            table, version * ENTRY.size, len(table) + offset, size, position, width
        )
    return bytes(table + bodies), records


@lru_cache(maxsize=len(CATALOGS))
def installed(receiver=touch_observer.PRELOAD_SOURCE):
    """Metadata alone is sufficient for a controller without a local EFI."""
    manifest = CATALOGS.get(receiver)
    if manifest is None or not manifest.exists():
        return {}
    record = json.loads(manifest.read_text())
    if record["receiver"] != receiver:
        return {}
    return record["programs"]


def compact(release, receiver):
    """Return the staging request, or None for the ordinary upload path."""
    if receiver not in CATALOGS or len(release) <= HEADER:
        return None
    _, version, size, _, _, digest = live_x86.HEADER.unpack_from(release)
    record = installed(receiver).get(str(version))
    body = release[HEADER:]
    if not record or record["size"] != size or len(body) != size:
        return None
    pos, width = record["position"], record["width"]
    if (
        not 0 <= pos <= pos + width <= size
        or HEADER + width > 512
        or sha256(body).digest() != digest
        or fixed_digest(release, body, pos, width) != record["fixed_sha256"]
    ):
        return None
    return release[:HEADER] + body[pos : pos + width]
