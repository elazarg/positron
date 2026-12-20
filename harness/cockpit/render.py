"""Encode a 960 by 520 vector scene for the dedicated display runtime."""

import struct
import time

from harness.cockpit import scene


class Canvas:
    def __init__(self):
        self.commands = []

    def _add(self, op, x, y, color, suffix):
        spec = (
            bytes([op]) + color.to_bytes(3, "big") + struct.pack("<hh", x, y) + suffix
        )
        if len(spec) > 128:
            raise ValueError("Command too long")
        self.commands.append(spec)

    def rect(self, x, y, w, h, color):
        self._add(0, x, y, color, struct.pack("<hh", w, h))

    def line(self, x1, y1, x2, y2, color):
        self._add(1, x1, y1, color, struct.pack("<hh", x2, y2))

    def circle(self, x, y, r, color):
        self._add(2, x, y, color, struct.pack("<hh", r, 0))

    def text(self, x, y, text, color, scale=1):
        chars = text.encode("ascii")
        self._add(128 + len(chars), x, y, color, bytes([scale]) + chars)

    def blocks(self):
        yield from blocks(b"".join(self.commands))


def blocks(data):
    for i in range(0, len(data), 128):
        yield data[i : i + 128]


def field(key, value):
    value = scene.clean(value)
    if any(ord(c) < 32 or ord(c) > 126 for c in value) or not value.strip():
        raise ValueError("Use one printable line per dashboard field")
    if len(value) > {"NOW": 88, "NEXT": 88, "DETAIL": 44, "LOG": 61}.get(key, 95):
        raise ValueError("Text too long for " + key)
    return (key + " " + value).encode("ascii")


def log(text, at=None):
    return field("LOG", time.strftime("%H:%M:%S ", time.gmtime(at)) + text)


def belief(i, b):
    status = {"confirmed": "+", "fault": "!"}.get(b["state"], "?")
    return field(
        f"B{i}",
        status
        + scene.fit(b["title"], 44).replace("|", "/")
        + "|"
        + scene.fit(b["detail"], 44),
    )


def update(*, now=None, next_step=None, note=None, detail=None, beliefs=None):
    lines = []
    if now:
        lines.append(field("NOW", now))
    if next_step:
        lines.append(field("NEXT", next_step))
    if detail:
        lines.append(field("DETAIL", detail))
    for code, entry in (beliefs or {}).items():
        if str(code) not in ("1", "2", "3"):
            raise ValueError("Expected belief 1, 2 or 3")
        lines.append(belief(code, entry))
    if note:
        lines.append(log(note))
    if not lines:
        raise ValueError("Provide a dashboard field")
    return b"\n".join(lines)


def template(state):
    c = Canvas()
    scene.draw(c, state)
    commands = b"".join(c.commands)
    rows = [
        field("NOW", state["now"]),
        *(
            []
            if state.get("desktop") and state["next"] is None
            else [field("NEXT", state["next"])]
        ),
        field("DETAIL", state["detail"]),
    ]
    for i, b in enumerate(state["beliefs"], 1):
        if i <= 2 or b["state"] == "fault":
            rows.append(belief(i, b))
    rows.extend(
        log(scene.fit(e["text"], 52), e["at"])
        for e in reversed(state.get("events", [])[:4])
    )
    raw = commands + b"\n".join(rows)
    if len(raw) > 5504:
        raise ValueError("Layout exceeds dashboard memory")
    return struct.pack("<HHH", len(commands), len(c.commands), len(raw)), raw


METRICS = (
    "magic",
    "frames",
    "edits",
    "received",
    "pmu_version",
    "general",
    "general_bits",
    "fixed",
    "fixed_bits",
    "tsc_khz",
    "window_ms",
    "dispatches_s",
    "polls_s",
    "changes_s",
    "mean_us",
    "peak_us",
    "windows",
    "performance",
    "graphics_us",
)


async def status(op):
    raw = (await op.request(offset=17)).data
    if len(raw) != 4 * len(METRICS) or raw[:4] != b"VIS8":
        raise ValueError("Expected a text dashboard")
    return dict(zip(METRICS, struct.unpack("<19I", raw), strict=True))


async def keyboard(op):
    """Only the destination is public. The note has a separate Keep action."""
    data = (await op.request(offset=22)).data
    destinations = ("dashboard", "local pad", "notebook")
    if len(data) != 2 or data[1] or data[0] >= len(destinations):
        raise ValueError("Invalid keyboard destination")
    return destinations[data[0]]


async def focus(op):
    """Only aggregate results of local input. No key or pointer stream."""
    fields = (
        "pin",
        "held",
        "commits",
        "cancellations",
        "windows",
        "last_us",
        "peak_us",
        "over_budget",
        "age_ms",
        "sample",
        "usb_presses",
    )
    report = await op.request(offset=20)
    if getattr(report, "retried_report", False):
        # Page 20 only samples dashboard state. Ask once for a new sample
        # after a reconnect. Other report handlers can have side effects.
        report = await op.request(offset=20)
        if report.retried_report:
            raise ValueError("Current selection unknown after two retried reports")
    raw = report.data
    if len(raw) != 44:
        raise ValueError("Expected a generation 11 selection report")
    data = dict(zip(fields, struct.unpack("<11I", raw), strict=True))
    if data["pin"] > 8 or data["held"] > 1:
        raise ValueError("Invalid local selection")
    for key in ("age_ms", "sample"):
        if data[key] == 0xFFFFFFFF:
            data[key] = None
    return data


async def wifi_report(op):
    """Last public Wi-Fi report held by both device views on generation 13."""
    raw = (await op.request(offset=23)).data
    if len(raw) != 83:
        raise ValueError("Unexpected Wi-Fi report size")
    result = {}
    for key, value in zip(
        ("now", "evidence", "utc", "state"),
        struct.unpack("<21s45s9s8s", raw),
        strict=True,
    ):
        text, end, padding = value.partition(b"\0")
        if not end or any(padding) or any(b < 32 or b > 126 for b in text):
            raise ValueError("Invalid Wi-Fi report")
        result[key] = text.decode("ascii")
    return result if any(result.values()) else None


async def text(op, data, *, wifi=False):
    if not 0 < len(data) <= 128:
        raise ValueError("An atomic text update must fit in 128 bytes")
    start = time.monotonic()
    await op.request(12, 17 if wifi else 9, data)
    return {
        "bytes": len(data),
        "blocks": 1,
        "ack_ms": round(1000 * (time.monotonic() - start), 2),
    }


async def render(op, state):
    header, raw = template(state)
    before = await status(op)
    await op.request(12, 10, header)
    parts = list(blocks(raw))
    for i, block in enumerate(parts):
        await op.request(12, 256 + i * 128, block)
    await op.request(12, 11)
    after = await status(op)
    if after["frames"] != before["frames"] + 1 or after["received"]:
        raise ValueError("Incomplete scene")
    return {
        "blocks": len(parts),
        "bytes": len(raw) + len(header),
        "commands": struct.unpack("<HHH", header)[1],
        "graphics_us": after["graphics_us"],
    }


async def details(op):
    """Native page timing and aggregate touch results. No contact data."""
    fields = (
        "flips",
        "changed",
        "flip_us",
        "map_us",
        "stats_us",
        "requested_mode",
        "mode_error",
        "precision_reports",
        "taps",
        "button_presses",
    )
    return dict(
        zip(
            fields,
            struct.unpack("<10I", (await op.request(offset=19)).data),
            strict=True,
        )
    )
