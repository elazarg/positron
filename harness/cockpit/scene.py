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


# Order and positions match the resident's 1–8 shortcuts and 133×44 hit areas.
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


def _annotation(c, annotation, node, active, digit):
    _, fallback, right, y, elbow, tx, ty = annotation
    color = COLORS.get(node.get("state"), MUTED)
    x = 493 if right else 29
    anchor = 484 if right else 158
    if digit:
        # Only the resident knows which card is pinned.
        frame(c, x - 6, y - 17, 133, 44)
    elif active:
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
    if digit:
        c.rect(x - 3, y - 11, 11, 11, color)
        c.text(x, y - 9, str(digit), BG)
    else:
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
    if state.get("desktop"):
        version += f".{state['minor']}"
    c.text(610 - len(version) * 6, 72, version, CYAN)


def _interactive(state):
    return (state.get("generation") or 0) >= 11


def diagram(c, state):
    interactive = _interactive(state)
    hw = {node.get("id"): node for node in state.get("hardware", [])}
    frame(c, 12, 52, 618, 316)
    c.text(29, 68, fit(state.get("target") or "Target", 19), TEXT, 2)
    c.text(29, 90, fit(state.get("model"), 30), SUB)
    _version(c, state)
    machine(c, COLORS.get(hw.get("pad", {}).get("state"), MUTED))
    for digit, annotation in enumerate(NODES, 1):
        key = annotation[0]
        active = not interactive and key == state.get("focus")
        _annotation(c, annotation, hw.get(key, {}), active, digit if interactive else 0)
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


def narrative(c, desktop=False):
    frame(c, 642, 52, 306, 166)
    c.rect(642, 52, 3, 166, CYAN)
    c.text(660, 68, "NOW", CYAN)
    c.line(660, 148, 929, 148, BORDER)
    c.text(660, 162, "NEXT", CYAN)
    frame(c, 642, 230, 306, 278)
    c.text(660, 246, "SYSTEM STATUS" if desktop else "BELIEF STATE", TEXT, 2)
    for y in (273, 348, 423):
        c.line(660, y, 928, y, BORDER)
    if desktop:
        return  # The resident paints view controls or a controller alert here.
    c.rect(660, 433, 5, 5, CYAN)
    c.text(671, 432, "LOCAL", CYAN)
    c.text(660, 447, "POINTER REPORTS", TEXT, 2)


def draw(c, state):
    """Reserve the 160 by 92 area at (446,399) for native input or telemetry."""
    interactive = _interactive(state)
    c.rect(0, 0, 960, 520, BG)
    orbit(c, 32, 24, 19, 8, 16, CYAN)
    c.rect(28, 23, 9, 2, TEXT)
    cross(c, 50, 17, 4, GREEN)
    c.text(68, 17, "P O S I T R O N", TEXT, 2)
    c.line(268, 16, 268, 31, BORDER)
    workspace = (state.get("generation") or 0) >= 12
    desktop = state.get("desktop", False)
    if desktop:
        c.text(281, 21, "DASHBOARD", TEXT)
        c.text(351, 21, "1-8 SELECT   0 CLEAR   ESC TYPE", CYAN)
    elif workspace:
        c.text(281, 21, "DASHBOARD", TEXT)
        c.text(351, 21, "1-8 PIN  0 CLEAR  TAB VIEW  ESC PAD", CYAN)
    elif interactive:
        c.text(288, 21, "HARDWARE MAP", SUB)
        c.text(374, 21, "1-8 PIN  0 CLEAR  TAB VIEW", CYAN)
    else:
        c.text(288, 21, "HARDWARE OBSERVER", SUB)
    operator = fit(state.get("operator") or "Operator", 14)
    x = 580 if workspace else 548
    c.text(x, 21, operator, TEXT)
    c.line(max(640, x + 6 * len(operator) + 6) if workspace else 640, 24, 675, 24, TEAL)
    c.text(690, 21, fit(state.get("transport", "Bluetooth LE"), 17), CYAN)
    _link(c, state)
    diagram(c, state)
    narrative(c, desktop)
    frame(c, 12, 380, 618, 128)
    c.text(29, 396, "ACTIVITY" if desktop else "EVENT LOG", TEXT, 2)
    c.line(29, 420, 411, 420, BORDER)
    c.text(
        299,
        401,
        ("LOCAL BOOT" if desktop else "MAP / LOCAL BOOT")
        if state.get("sampled_at") is None
        else time.strftime("MAP / %H:%M:%S UTC", time.gmtime(state["sampled_at"])),
        SUB,
    )
    if not interactive:
        c.text(404, 21, "TAB / METRICS", CYAN)
    c.line(426, 395, 426, 492, BORDER)
    frame(c, 445, 398, 162, 94, TEAL, PANEL if interactive else BG)
    title = "LOCAL TRACE" if interactive else "POINTER"
    if (state.get("generation") or 0) >= 13:
        title = "DEVICE DETAIL"
    x = 526 - 3 * len(title)
    c.text(x, 387, title, SUB)
    c.line(445, 390, x - 9, 390, BORDER)
    c.line(x + 6 * len(title) + 6, 390, 606, 390, BORDER)


def _link(c, state):
    link = state.get("link", "unknown")
    tone = COLORS.get(link, MUTED)
    frame(c, 807, 11, 141, 27, BORDER, PANEL)
    c.rect(820, 22, 6, 6, tone)
    c.text(836, 21, fit(link, 17), tone)
