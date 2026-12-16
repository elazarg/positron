"""Native 960 by 520 hardware observer. All labels come from the public snapshot."""

import itertools
import math
import textwrap
import time

BG = 0x071521
PANEL = 0x0A2030
BORDER = 0x25495C
SUB = 0x8DB0C6
TEXT = 0xE1F5FF
CYAN = 0x69E2F4
GREEN = 0x70F5BF
AMBER = 0xFFCA75
RED = 0xFF8E7E
MUTED = 0x6F90A2
INK = 0x123245
TEAL = 0x2E7A8D
COLORS = {
    "online": GREEN,
    "active": GREEN,
    "confirmed": GREEN,
    "detected": CYAN,
    "idle": CYAN,
    "connecting": AMBER,
    "likely": AMBER,
    "uncertain": AMBER,
    "fault": RED,
    "offline": RED,
    "stale": AMBER,
}


def clean(s):
    return (
        str(s or "")
        .upper()
        .replace("²", "2")
        .replace("·", "/")
        .replace("—", "-")
        .replace("–", "-")
        .encode("ascii", "replace")
        .decode()
    )


def fit(s, n):
    s = clean(s)
    return s if len(s) <= n else s[: n - 3].rstrip() + "..."


def path(c, color, *points):
    for a, b in itertools.pairwise(points):
        c.line(*a, *b, color)


def frame(c, x, y, w, h, color=BORDER, fill=PANEL):
    c.rect(x, y, w, h, color)
    c.rect(x + 1, y + 1, w - 2, h - 2, fill)


def cross(c, x, y, size, color):
    c.rect(x - size, y - 1, 2 * size + 1, 3, color)
    c.rect(x - 1, y - size, 3, 2 * size + 1, color)


def orbit(c, x, y, a, b, count, color):
    points = []
    for i in range(count + 1):
        t = 2 * math.pi * i / count
        u, v = a * math.cos(t), b * math.sin(t)
        points.append((round(x + 0.94 * u + 0.34 * v), round(y - 0.34 * u + 0.94 * v)))
    path(c, color, *points)


def machine(c, pad):
    """An oblique line drawing. Leader endpoints are schematic, not board positions."""
    # Deck, bevel, vents and hinge.
    path(c, CYAN, (229, 217), (158, 289), (380, 314), (451, 241), (229, 217))
    path(c, TEAL, (158, 289), (158, 297), (380, 322), (451, 249), (451, 241))
    path(c, TEAL, (380, 314), (380, 322))
    path(c, TEAL, (164, 289), (230, 221), (444, 244), (380, 310), (164, 289))
    c.line(172, 294, 188, 296, GREEN)
    c.line(252, 302, 286, 306, TEAL)
    for x, y in ((229, 220), (405, 239)):
        c.line(x, y, x + 32, y + 4, CYAN)

    # Keyboard grid in deck coordinates.
    def key(x, y):
        return (round(229 + x - y), round(217 + x * 0.11 + y))

    for y in range(9, 46, 6):
        c.line(*key(14, y), *key(207, y), TEAL)
        c.line(*key(14, y + 1), *key(207, y + 1), INK)
    for i in range(16):
        x = 14 + round(193 * i / 15)
        c.line(*key(x, 9), *key(x, 39 if 4 < i < 10 else 45), TEAL)
    for y in (46, 51, 56, 61):
        c.line(*key(178, y), *key(203, y), BORDER)
    # A local highlight for the touchpad, always tied to the actual status.
    path(c, pad, key(76, 50), key(145, 50), key(145, 68), key(76, 68), key(76, 50))
    for x in range(79, 145, 5):
        c.line(*key(x, 51), *key(x, 66), TEAL)
    c.line(*key(76, 64), *key(145, 64), pad)
    c.line(*key(111, 64), *key(111, 68), pad)
    # Screen chassis and faint grid.
    path(c, TEAL, (229, 217), (236, 92), (241, 88), (461, 112), (464, 116))
    path(c, CYAN, (229, 217), (240, 92), (464, 116), (451, 241), (229, 217))
    path(c, TEAL, (235, 210), (246, 100), (456, 122), (445, 233), (235, 210))
    for x in range(1, 14):
        c.line(
            246 + x * 15,
            100 + round(22 * x / 14),
            235 + x * 15,
            210 + round(23 * x / 14),
            INK,
        )
    for i in range(1, 8):
        c.line(
            246 - round(11 * i / 8),
            100 + round(110 * i / 8),
            456 - round(11 * i / 8),
            122 + round(111 * i / 8),
            INK,
        )
    c.rect(350, 106, 3, 2, CYAN)
    c.line(323, 222, 355, 226, TEAL)
    # Anti-hydrogen mark. Negative centre and a single orbiting positron.
    c.circle(345, 166, 43, BORDER)
    c.line(267, 166, 423, 166, BORDER)
    c.line(345, 119, 345, 213, BORDER)
    orbit(c, 345, 166, 75, 24, 38, CYAN)
    c.circle(345, 166, 12, TEAL)
    c.circle(345, 166, 8, CYAN)
    c.rect(341, 165, 9, 3, TEXT)
    c.circle(416, 140, 10, TEAL)
    c.rect(409, 133, 15, 15, PANEL)
    cross(c, 416, 140, 6, GREEN)


# Left and right annotations. Avoid claiming an unknown device is present.
NODES = (
    ("ble", "Bluetooth", 0, 125, 196, 251, 106),
    ("cpu", "Processor", 0, 176, 213, 252, 221),
    ("usb", "USB host", 0, 227, 181, 194, 253),
    ("keys", "Keyboard", 0, 278, 166, 248, 271),
    ("display", "Display", 1, 125, 473, 449, 132),
    ("wifi", "Wi-Fi", 1, 176, 467, 441, 195),
    ("i2c", "I2C host", 1, 227, 464, 424, 257),
    ("pad", "Touchpad", 1, 278, 457, 309, 291),
)


def _annotation(c, annotation, node, active):
    _, fallback, right, y, elbow, tx, ty = annotation
    color = COLORS.get(node.get("state"), MUTED)
    x = 493 if right else 29
    anchor = 484 if right else 158
    if active:
        frame(c, x - 6, y - 17, 133, 44, color, INK)
    path(
        c,
        color if active else TEAL,
        (anchor, y),
        (elbow, y),
        (elbow + abs(ty - y) * (-1 if right else 1), ty),
        (tx, ty),
    )
    c.rect(tx - 2, ty - 2, 5, 5, color)
    if active:
        c.circle(tx, ty, 6, color)
    c.rect(x, y - 8, 5, 5, color)
    c.text(x + 11, y - 9, fit(node.get("name", fallback), 18), color)
    lines = textwrap.wrap(clean(node.get("detail", "No report")), 20)
    for i, line in enumerate(lines[:2]):
        c.text(x, y + 3 + 10 * i, line, TEXT if active else SUB)


def _version(c, state):
    c.rect(471, 65, 145, 20, PANEL)
    gen = state.get("generation")
    version = (
        ("TRIAL" if state.get("trial") else "RUNTIME")
        + "  "
        + (f"V{gen}" if gen else "--")
    )
    c.text(610 - len(version) * 6, 72, version, CYAN)


def diagram(c, state):
    hw = {node.get("id"): node for node in state.get("hardware", [])}
    frame(c, 12, 52, 618, 316)
    c.text(29, 68, fit(state.get("target") or "Target", 19), TEXT, 2)
    c.text(29, 90, fit(state.get("model"), 30), SUB)
    _version(c, state)
    machine(c, COLORS.get(hw.get("pad", {}).get("state"), MUTED))
    for annotation in NODES:
        key = annotation[0]
        _annotation(c, annotation, hw.get(key, {}), key == state.get("focus"))
    c.line(28, 333, 612, 333, BORDER)
    for x, tone, label in (
        (29, GREEN, "ACTIVE"),
        (92, CYAN, "DETECTED"),
        (169, AMBER, "UNCERTAIN"),
        (250, RED, "FAULT"),
        (310, MUTED, "UNKNOWN"),
    ):
        c.rect(x, 347, 5, 5, tone)
        c.text(x + 10, 346, label, SUB)
    if state.get("tables") is not None:
        label = str(state["tables"]) + " ACPI TABLES"
        c.text(611 - len(label) * 6, 346, label, SUB)


def narrative(c, state):
    frame(c, 642, 52, 306, 166)
    c.rect(642, 52, 3, 166, CYAN)
    c.text(660, 68, "NOW", CYAN)
    title = textwrap.wrap(clean(state.get("now") or "Awaiting report"), 22)
    for i, line in enumerate(title[:2]):
        c.text(660, 85 + 17 * i, line, TEXT, 2)
    c.text(660, 126, fit(state.get("detail"), 44), SUB)
    c.line(660, 148, 929, 148, BORDER)
    c.text(660, 162, "NEXT", CYAN)
    steps = clean(state.get("next") or "Awaiting controller")
    scale = 2 if len(steps) <= 39 else 1
    for i, line in enumerate(textwrap.wrap(steps, 44 // scale)[:2]):
        c.text(660, 178 + 16 * i, line, TEXT, scale)
    frame(c, 642, 230, 306, 278)
    c.text(660, 246, "BELIEF STATE", TEXT, 2)
    for i, b in enumerate(state.get("beliefs", [])[:3]):
        y = 282 + 75 * i
        label = clean(b.get("state", "unknown"))
        tone = COLORS.get(b.get("state"), MUTED)
        c.line(660, y - 9, 928, y - 9, BORDER)
        c.rect(660, y + 1, 5, 5, tone)
        c.text(671, y, fit(label, 28), tone)
        title = clean(b.get("title"))
        c.text(660, y + 15, fit(title, 44), TEXT, 2 if len(title) <= 22 else 1)
        for j, line in enumerate(textwrap.wrap(clean(b.get("detail")), 44)[:2]):
            c.text(660, y + 38 + j * 10, line, SUB)


def draw(c, state):
    """Draw one snapshot. The 160 by 92 area at (446,399) belongs to the pointer."""
    c.rect(0, 0, 960, 520, BG)
    orbit(c, 32, 24, 19, 8, 16, CYAN)
    c.rect(28, 23, 9, 2, TEXT)
    cross(c, 50, 17, 4, GREEN)
    c.text(68, 17, "P O S I T R O N", TEXT, 2)
    c.line(268, 16, 268, 31, BORDER)
    c.text(288, 21, "HARDWARE OBSERVER", SUB)
    c.text(548, 21, fit(state.get("operator") or "Operator", 14), TEXT)
    c.line(640, 24, 675, 24, TEAL)
    c.text(690, 21, fit(state.get("transport", "Bluetooth LE"), 17), CYAN)
    _link(c, state)
    diagram(c, state)
    narrative(c, state)
    frame(c, 12, 380, 618, 128)
    c.text(29, 396, "EVENT LOG", TEXT, 2)
    c.line(29, 420, 411, 420, BORDER)
    _events(c, state)
    c.line(426, 395, 426, 492, BORDER)
    frame(c, 445, 398, 162, 94, TEAL, BG)
    c.text(505, 387, "POINTER", SUB)
    c.line(445, 390, 496, 390, BORDER)
    c.line(553, 390, 606, 390, BORDER)


def _link(c, state):
    link = state.get("link", "unknown")
    tone = COLORS.get(link, MUTED)
    frame(c, 807, 11, 141, 27, BORDER, PANEL)
    c.rect(820, 22, 6, 6, tone)
    c.text(836, 21, fit(link, 17), tone)


def _events(c, state):
    at = state.get("sampled_at")
    label = time.strftime("AS OF %H:%M:%S UTC", time.gmtime(at)) if at else "UTC"
    c.rect(299, 399, 112, 12, PANEL)
    c.text(411 - 6 * len(label), 401, label, SUB)
    c.rect(29, 427, 385, 68, PANEL)
    events = state.get("events", [])
    for i, e in enumerate(events[:4]):
        stamp = (
            time.strftime("%H:%M:%S", time.gmtime(e["at"]))
            if e.get("at")
            else "--:--:--"
        )
        y = 431 + i * 18
        c.text(29, y, stamp, SUB)
        c.rect(88, y + 1, 5, 5, COLORS.get(e.get("state"), MUTED))
        c.text(102, y, fit(e.get("text"), 52), TEXT if i == 0 else SUB)
    if not events:
        c.text(29, 434, "AWAITING THE FIRST OBSERVATION", SUB)


def draw_status(c, state):
    """Refresh the link, current activity and belief state without the map."""
    _link(c, state)
    narrative(c, state)


def draw_dynamic(c, state):
    """Refresh the status, runtime version, pointer label and log. Preserve cursor."""
    draw_status(c, state)
    _version(c, state)
    _events(c, state)
    node = next(
        (item for item in state.get("hardware", []) if item.get("id") == "pad"), {}
    )
    active = state.get("focus") == "pad"
    if not active:
        c.rect(487, 261, 133, 44, PANEL)
    _annotation(c, NODES[-1], node, active)
