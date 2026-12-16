"""Compile the shell's surrounding screen on the operator, separate from the EFI."""

from harness import ble_monitor_screen as ui

LABELS = 35520


def display():
    # Uniform span fills cover the available surface. All coordinates for
    # captions are relative to the centered 496 x 352 legacy text console.
    source = """
        screen r0
        addi r1 r0 0
        shl r1 16
        shr r1 16
        addi r2 r0 0
        shr r2 16
        set r3 496
        addi r12 r1 0
        sub r12 r3
        shr r12 1
        set r3 368
        addi r13 r2 0
        sub r13 r3
        shr r13 1
        set r3 0
        set r11 1
        shl r11 16
    """
    for i, (end, rgb) in enumerate(((76, ui.HEADER), (77, ui.CYAN), (324, 0x071521),
                                    (325, ui.RULE), (None, ui.NAVY))):
        bound = f"addi r9 r13 {end}" if end else "addi r9 r2 0"
        source += f"""
            {bound}
            set r0 {rgb >> 8}
            shl r0 8
            addi r0 r0 {rgb & 255}
            band{i}:
            addi r4 r3 0
            shl r4 16
            set r5 0
            stripe{i}:
            span r0 r4 64
            addi r4 r4 64
            addi r5 r5 64
            addi r6 r5 0
            lt r6 r1
            jnz r6 stripe{i}
            addi r3 r3 1
            addi r6 r3 0
            lt r6 r9
            jnz r6 band{i}
        """
    source += "shl r13 16\nadd r12 r13\n"
    labels = bytearray()
    for i, (x, y, k, rgb, line) in enumerate((
            (0, 20, 4, ui.WHITE, "POSITRON"),
            (352, 31, 2, ui.MINT, "LIVE / X86"),
            (0, 100, 2, ui.CYAN, "T  THINKPAD"),
            (268, 100, 2, ui.MINT, "P  PREDATOR"),
            (0, 126, 1, ui.DIM, "NEW COMMANDS / DEFINITIONS"),
            (268, 126, 1, ui.DIM, "LOCAL RULES / KEYBOARD"),
            (0, 163, 2, ui.WHITE, "CONTROL"),
            (268, 163, 2, ui.WHITE, "TERMINAL"),
            (0, 338, 1, ui.CYAN, "HELP   WHERE   LOCAL   HW"),
            (268, 338, 1, ui.DIM, "BLE / UNENCRYPTED"),
    )):
        base = LABELS + len(labels)
        for ch in line:
            labels.extend(ui.FONT[ch][:7] if ch != " " else bytes(7))
        source += f"""
            set r0 {rgb >> 8}
            shl r0 8
            addi r0 r0 {rgb & 255}
            set r1 {y}
            shl r1 16
            add r1 r12
            addi r1 r1 {x}
            set r2 {base}
            set r3 {LABELS + len(labels)}
            letter{i}:
            addi r4 r1 0
            set r5 7
            scan{i}:
            load r6 r2 0
            shl r6 24
            addi r7 r4 0
            bit{i}:
            addi r8 r6 0
            shr r8 31
            jz r8 off{i}
            addi r8 r7 0
            set r9 {k}
            dot{i}:
            span r0 r8 {k}
            add r8 r11
            sub r9 r14
            jnz r9 dot{i}
            off{i}:
            addi r7 r7 {k}
            shl r6 1
            jnz r6 bit{i}
            set r8 {k}
            shl r8 16
            add r4 r8
            addi r2 r2 1
            sub r5 r14
            jnz r5 scan{i}
            addi r1 r1 {k * 6}
            addi r8 r2 0
            lt r8 r3
            jnz r8 letter{i}
        """
    if LABELS + len(labels) > 36864:
        raise ValueError("Screen labels overlap the rule table")
    return source + "set r1 0\n", bytes(labels)
