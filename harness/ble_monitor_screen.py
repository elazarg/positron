"""Render a hardware and access snapshot using the x86 Bluetooth VM's canvas."""

from harness.x86_ble import assemble
from harness.x86_boot import GLYPHS

BASE = 0x8000
NAVY, HEADER, RULE = 0x081B29, 0x102E40, 0x224257
WHITE, DIM, CYAN, MINT, GOLD = 0xEFF7FF, 0xA4BDCE, 0x61DDEB, 0x60E6AD, 0xF5C17E

FONT = {ch: bytes(row << 3 for row in rows) + b"\0" for rows, ch in GLYPHS.items()}
FONT[":"] = bytes([0, 0x20, 0x20, 0, 0x20, 0x20, 0, 0])
FONT["."] = bytes([0, 0, 0, 0, 0, 0, 0x20, 0])

# Eight-pixel pictograms, one per resource.
ICONS = (
    "24247e42427e2424",  # controller
    "1058341834581000",  # Bluetooth
    "0040201020400f00",  # program
    "00ffa5a5ff5a0000",  # RAM
    "7e4242427e183c00",  # screen
    "00ff81abd599ff00",  # keyboard
    "007e813c42180000",  # Wi-Fi
    "3c425a5242467e00",  # disk
    "183c5a1818427e00",  # removable loader
)


def _identity(word):
    if not 0 <= word <= 0xFFFFFFFF:
        raise ValueError("Expected a 32-bit PCI identity")
    if word & 0xFFFF in (0, 0xFFFF):
        return "NO ID"
    return f"{word & 0xFFFF:04X}:{word >> 16:04X}"


def rows(usb_id, wifi_id):
    """PCI words are sampled. Other rows describe the current image's interfaces."""
    usb = _identity(usb_id)
    wifi = _identity(wifi_id)
    known = usb_id in (0xA36D8086, 0x7E7D8086, 0x000D1B36)
    wireless = wifi_id in (0xA3708086, 0x7E408086)
    return (
        ("USB HOST" if known else "PCI 14.0", usb, "RADIO ONLY" if known else "UNKNOWN", CYAN if known else DIM),
        ("BLUETOOTH", "GATT", "COMMANDS", MINT),
        ("PROGRAM", "4 KIB", "LOAD / RUN", MINT),
        ("VM RAM", "64 KIB", "READ / WRITE", MINT),
        ("CANVAS", "256 X 128", "DRAW", MINT),
        ("KEYBOARD", "BUILT-IN", "LOCAL INPUT", CYAN),
        ("WI-FI" if wireless else "PCI 14.3", wifi, "ID ONLY" if wifi != "NO ID" else "UNKNOWN",
         GOLD if wifi != "NO ID" else DIM),
        ("DISK", "INTERNAL", "NO ACCESS", DIM),
        ("LOADER", "UEFI", "USB UPDATE", DIM),
    )


def tiles(entries, title="CONTROL MAP", subtitle="SNAPSHOT", icons=ICONS):
    palette = (WHITE, DIM, CYAN, MINT, GOLD)
    atlas = {}
    commands = bytearray()

    def tile(x, y, color, bits):
        if any(bits):
            glyph = atlas.setdefault(bits, len(atlas))
            commands.extend((x, y, glyph, palette.index(color) * 3))

    def label(x, y, color, text):
        for i, ch in enumerate(text):
            if ch != " ":
                tile(x + i * 6, y, color, FONT[ch])

    # A negative center and a positive particle on the outer orbit.
    def atom(x, y):
        x, y = x - 12, y - 8
        if abs(x - 8) <= 3 and abs(y + 4) <= 3:
            if abs(x - 8) + abs(y + 4) <= 2 and (x == 8 or y == -4):
                return MINT
            return None
        if y == 0 and abs(x) <= 2:
            return WHITE
        radius = (3 * x - y) ** 2 + 6 * (x + 3 * y) ** 2
        if 790 <= radius <= 1525:
            return CYAN

    for x in range(0, 24, 8):
        for y in (0, 8):
            for color in (CYAN, WHITE, MINT):
                bits = bytes(sum(128 >> c for c in range(8) if atom(x + c, y + r) == color)
                             for r in range(8))
                tile(5 + x, 2 + y, color, bits)
    label(36, 7, CYAN, title)
    label(249 - len(subtitle) * 6, 7, DIM, subtitle)

    for i, (name, detail, access, color) in enumerate(entries):
        y = 25 + 11 * i + 2 * (i >= 2) + 2 * (i >= 6)
        tile(8, y, color, bytes.fromhex(icons[i]))
        label(23, y, WHITE, name)
        label(89, y, DIM, detail)
        tile(158, y, color, bytes([0, 0, 0x70, 0x70, 0x70, 0, 0, 0]))
        label(168, y, color, access)

    palette_bytes = b"".join(rgb.to_bytes(3, "big") for rgb in palette)
    return palette_bytes, b"".join(atlas), bytes(commands)


def screen(usb_id: int, wifi_id: int) -> tuple[bytes, bytes]:
    """Return VM code and a read-only blob to place at 0x8000 until HALT."""
    palette, atlas, commands = tiles(rows(usb_id, wifi_id))
    return assemble(renderer(palette, atlas, commands) + "halt"), palette + atlas + commands


def renderer(palette, atlas, commands):
    """Assembly for the canvas with r1 initially zero. Falls through when complete."""
    glyphs = BASE + len(palette)
    start = glyphs + len(atlas)
    # Paint solid horizontal bands in increasing framebuffer order.
    fills = []
    for i, (end, rgb) in enumerate(((20, HEADER), (21, RULE), (45, NAVY), (46, RULE),
                                    (91, NAVY), (92, RULE), (128, NAVY))):
        fills.append(f"""
            set r0 {rgb >> 8}
            shl r0 8
            addi r0 r0 {rgb & 255}
            set r2 {end * 256}
            fill{i}:
            plot r0 r1
            addi r1 r1 1
            addi r3 r1 0
            lt r3 r2
            jnz r3 fill{i}
        """)
    # Each command is x, y, tile index, palette offset. Tile rows are
    # MSB-first, with zero bits transparent and trailing blanks skipped.
    return "".join(fills) + f"""
        set r6 {start}
        set r8 {start + len(commands)}
        set r9 1
        tile:
        load r1 r6 1
        shl r1 8
        load r5 r6 0
        add r1 r5
        load r2 r6 2
        shl r2 3
        load r7 r6 3
        load r0 r7 {BASE}
        shl r0 8
        load r5 r7 {BASE+1}
        add r0 r5
        shl r0 8
        load r5 r7 {BASE+2}
        add r0 r5
        set r3 8
        row:
        load r4 r2 {glyphs}
        shl r4 24
        addi r5 r1 0
        column:
        addi r7 r4 0
        shr r7 31
        jz r7 skip
        plot r0 r5
        skip:
        addi r5 r5 1
        shl r4 1
        jnz r4 column
        addi r1 r1 256
        addi r2 r2 1
        sub r3 r9
        jnz r3 row
        addi r6 r6 4
        addi r7 r6 0
        lt r7 r8
        jnz r7 tile
    """
