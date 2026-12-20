"""Boot mouse for the measured db35776 Predator controller layout.

Literal x64 bytes with four-byte relative branch displacements.
Microsoft ABI: EAX mouse(RCX receiver, EDX operation, R8 state[16]).
Call the byte following MUS1. Operations: 1 arm, 2 tick, 0 release.
State words 0..3 are phase, root port, packed VID/PID, report count.
The remaining words belong to this driver. A result with bit 31 set carries
three boot-mouse bytes, least significant first. Keep those bytes local.
"""


def mouse_bytes(*, logitech=False):
    body = bytearray(b"MUS1")
    labels = {}
    offsets = []

    def put(data):
        body.extend(bytes.fromhex(data))

    def mark(label):
        labels[label] = len(body)

    # Fix up the displacements together once every label has an address.
    jumps = {"je": "0f 84", "jne": "0f 85", "jb": "0f 82", "ja": "0f 87", "jmp": "e9"}

    def branch(condition, label, code=""):
        put(code)
        put(jumps[condition])
        offsets.append((len(body), label))
        put("00 00 00 00")

    def descriptor(kind, size):
        put(f"b9 80 06 00 {kind} {size}")
        branch("je", "drop", "48 8d 83 d0 fc 00 00 ff d0 85 c0")

    # Save nonvolatiles and leave Windows call space below an aligned stack.
    # RBX = installed EFI base, RBP = state, R12 = port 1 register,
    # R13 = xHCI context stride. The receiver owns all DMA storage.
    put("53 55 56 57 41 54 41 55 41 56 41 57 48 83 ec 28")
    put("48 89 cb 4c 89 c5 4c 8b a3 18 70 2e 00 49 81 c4 00 04 00 00")
    put("44 8b ab 00 70 2e 00")
    branch("je", "stop", "85 d2")
    branch("jne", "tick", "83 fa 01")

    # Arm only the already measured Intel host. Slot 1's live output
    # context must still name root port 14. Slot 2 must not be in use.
    branch("je", "empty", "83 7d 00 01")
    branch("je", "empty", "83 7d 00 02")
    put("48 89 ef 31 c0 b9 10 00 00 00 fc f3 ab")
    put("c7 45 00 03 00 00 00")
    branch("jne", "empty", "81 bb 8c 20 01 00 86 80 6d a3")
    branch("jne", "empty", "83 bb 04 70 2e 00 01")
    branch("jne", "empty", "80 bb 06 60 2e 00 0e")
    branch("jb", "empty", "80 bb 58 70 2e 00 02")
    branch("jb", "empty", "80 bb 5b 70 2e 00 0e")
    branch("ja", "empty", "80 bb 5b 70 2e 00 20")
    branch("je", "stride", "41 83 fd 20")
    branch("jne", "empty", "41 83 fd 40")
    mark("stride")
    branch("jne", "empty", "80 bb 24 f0 2e 00 00")
    branch("jne", "empty", "83 bb 54 80 2f 00 00")
    branch("jne", "empty", "48 83 bb 48 80 2f 00 00")
    put("c6 83 24 f0 2e 00 01 c7 45 00 01 00 00 00")

    mark("tick")
    branch("je", "active", "83 7d 00 02")
    branch("jne", "empty", "83 7d 00 01")

    if logitech:
        # Only port 5, connected at low speed outside reset. Do not require
        # PED here. The port can need a reset before it becomes enabled.
        branch("jne", "empty", "41 8b 44 24 40 25 11 3c 00 00 3d 01 08 00 00")
        put("be 10 00 00 00")
    else:
        # First scan: only already enabled low/full speed devices. Later
        # scans: one new port (before port reset its speed may be unknown).
        # Never choose the radio or a recognized high/super speed device.
        put("4c 89 e7 31 c9 31 d2 31 f6")
        mark("scan")
        branch("je", "advance", "83 f9 0d")
        branch("je", "advance", "8b 07 a8 01")
        branch("ja", "advance", "41 89 c0 c1 e8 0a 83 e0 0f 83 f8 02")
        branch("je", "advance", "0f ab ca 85 c0")
        branch("je", "advance", "41 f6 c0 02")
        put("0f ab ce")
        mark("advance")
        branch("jb", "scan", "48 83 c7 10 ff c1 3a 8b 5b 70 2e 00")
        branch("je", "first", "83 7d 3c 00")
        put("8b 75 10 f7 d6 21 d6")
        mark("first")
        branch("je", "empty", "89 55 10 c7 45 3c 01 00 00 00 85 f6")
        branch("jne", "empty", "8d 46 ff 85 f0")
    put("0f bc ce 8d 41 01 89 45 04 c1 e1 04 49 01 cc")
    put("c7 45 28 08 00 00 00")  # Default control endpoint MPS 8.
    put("48 6b 8b 28 21 01 00 64 48 8d 83 c0 dc 00 00 ff d0")
    mark("reset")
    put("c7 45 00 04 00 00 00")
    branch("je", "free", "41 8b 04 24 a8 01")
    wrong_speed = "jne" if logitech else "ja"
    branch(wrong_speed, "free", "c1 e8 0a 83 e0 0f 83 f8 02")
    put("41 c7 04 24 10 02 00 00")
    put("48 6b 8b 28 21 01 00 50 48 8d 83 c0 dc 00 00 ff d0")
    branch("jne", "free", "45 8b 34 24 44 89 f0 83 e0 13 83 f8 03")
    branch(wrong_speed, "free", "41 c1 ee 0a 41 83 e6 0f 41 8d 46 ff 83 f8 01")
    put("44 89 75 14")

    # Reset ONLY the second slot's device, input context, indices and
    # five rings [2f0000,2f8000). The radio has entirely separate rings.
    put("48 8d bb 00 00 2f 00 31 c0 b9 00 10 00 00 f3 48 ab")
    put("c7 45 00 05 00 00 00")
    branch("je", "quarantine", "b9 09 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    put("48 8d 83 00 00 2f 00 48 89 83 50 70 2e 00")
    put("48 8d bb 00 10 2f 00 c7 47 04 03 00 00 00")
    put("44 89 f0 c1 e0 14 0d 00 00 00 08 42 89 04 2f")
    put("8b 45 04 c1 e0 10 42 89 44 2f 04")
    put("4a 8d 14 6f 8b 45 28 89 42 10 c1 e0 10 83 c8 26 89 42 04")
    put("48 8d 83 01 40 2f 00 48 89 42 08")
    put("c7 45 00 06 00 00 00")
    branch("je", "drop", "b9 0b 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    put("48 6b 8b 28 21 01 00 0a 48 8d 83 c0 dc 00 00 ff d0")

    # Ask for just eight bytes first. If full speed advertises a larger
    # EP0 packet, disable and re-address once with that packet size.
    put("c7 45 00 07 00 00 00 48 8d b3 00 c0 6f 00")
    descriptor("01", "ba 08 00 00 00")
    branch("jne", "drop", "66 81 3e 12 01")
    branch("je", "device", "0f b6 46 07 3b 45 28")
    branch("jne", "drop", "41 83 fe 01")
    branch("jne", "drop", "83 7d 28 08")
    branch("jne", "drop", "8d 48 ff 85 c1")
    branch("ja", "drop", "83 e9 0f 83 f9 30")
    put("89 45 28")
    branch("je", "quarantine", "b9 0a 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    branch("jmp", "reset")

    mark("device")
    descriptor("01", "ba 12 00 00 00")
    branch("jne", "drop", "66 81 3e 12 01")
    put("8b 46 08 89 45 08")
    if logitech:
        branch("jne", "drop", "3d 6d 04 77 c0")  # 046D:C077 before configuration.
    descriptor("02", "ba 09 00 00 00")
    branch("ja", "drop", "44 0f b7 7e 02 41 8d 47 de 3d de 01 00 00")
    descriptor("02", "44 89 fa")

    # Config header (9), interface zero alt zero (9), HID (9),
    # interrupt IN EP 81 (7). No other interface can feed input here.
    branch("jne", "drop", "c7 45 00 08 00 00 00 66 81 3e 09 02")
    branch("jne", "drop", "66 44 39 7e 02")
    branch("je", "drop", "80 7e 04 00")
    branch("je", "drop", "0f b6 46 05 89 45 1c 85 c0")
    branch("jne", "drop", "81 7e 09 09 04 00 00")
    branch("jne", "drop", "81 7e 0d 01 03 01 02")
    branch("jne", "drop", "66 81 7e 12 09 21")
    branch("jne", "drop", "81 7e 1b 07 05 81 03")
    branch("ja", "drop", "0f b7 56 1f 8d 42 fd 83 f8 3d")
    branch("jne", "interval", "41 83 fe 02")
    branch("ja", "drop", "83 fa 08")
    mark("interval")
    branch("je", "drop", "89 55 18 0f b6 46 21 0f bd c0")
    put("83 c0 03 89 45 2c c1 e0 10")

    # Configure slot + DCI 3. Set Max ESIT payload and average TRB size.
    put("c7 45 00 09 00 00 00 c7 47 04 09 00 00 00")
    put("42 81 0c 2f 00 00 00 10")
    put("4a 8d 0c af 89 01 89 d0 c1 e0 10 09 d0 89 41 10")
    put("c1 e2 10 83 ca 3e 89 51 04")
    put("48 8d 83 01 60 2f 00 48 89 41 08")
    branch("je", "drop", "b9 0c 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    put("8b 4d 1c c1 e1 10 81 c9 00 09 00 00 31 d2")
    branch("je", "drop", "48 8d 83 d0 fc 00 00 ff d0 85 c0")
    # SET_PROTOCOL(BOOT), interface 0. No output reports.
    put("c7 45 00 0a 00 00 00 b9 21 0b 00 00 31 d2")
    branch("je", "drop", "48 8d 83 d0 fc 00 00 ff d0 85 c0")
    branch("jmp", "queue", "c7 45 00 02 00 00 00 31 f6")

    # Completion is delivered by the existing poll() while the radio
    # runs. Never wait for a human input event inside a runtime tick.
    mark("active")
    branch("jne", "detached", "8b 45 04 ff c8 c1 e0 04 41 8b 04 04 83 e0 03 83 f8 03")
    branch("je", "empty", "8b 83 50 80 2f 00 85 c0")
    branch("je", "report", "83 f8 01")

    # A short packet has the same drive_event result as an error.
    # Recover the completion for this exact TD from the consumed ring.
    put("44 8b 83 28 80 2f 00 b9 00 01 00 00")
    put("4c 8d 8b 00 e0 2e 00 44 8b 55 24 41 c1 e2 04")
    put("4e 8d 94 13 00 60 2f 00")
    mark("event")
    branch("jne", "older", "41 ff c8 41 0f b6 c0 c1 e0 04 49 8d 14 01 4c 39 12")
    branch("jne", "older", "8b 42 0c 25 00 fc 1f ff 3d 00 80 03 02")
    branch("jne", "transfer", "8b 42 08 89 c2 c1 ea 18 83 fa 0d")
    branch("ja", "transfer", "25 ff ff ff 00 8b 55 18 83 ea 03 39 d0")
    branch("jmp", "report")
    mark("older")
    branch("jne", "event", "ff c9")
    mark("transfer")
    branch("jmp", "drop", "c7 45 00 0c 00 00 00")
    mark("detached")
    branch("jmp", "drop", "c7 45 00 0b 00 00 00")
    mark("report")
    put("8b b3 00 d0 6f 00 81 e6 07 ff ff 00 81 ce 00 00 00 80 ff 45 0c")

    # One outstanding TD. Publish a toggle-cycle link at entry 255 on
    # every lap. All mouse buffers reside in the permanent slot 2 area.
    mark("queue")
    put("4c 8d 83 00 60 2f 00 8b 45 20 0f b6 c8 89 4d 24")
    put("89 ca c1 e2 04 4c 01 c2 48 8d bb 00 d0 6f 00")
    put("48 89 3a 8b 7d 18 89 7a 08")
    branch("jne", "publish", "89 c7 c1 ef 08 83 e7 01 83 f7 01 81 f9 fe 00 00 00")
    put("4c 89 42 10 c7 42 18 00 00 00 00 89 f9")
    put("81 c9 02 18 00 00 89 4a 1c ff c0")
    mark("publish")
    put("ff c0 89 45 20 81 cf 24 04 00 00 89 7a 0c")
    put("c7 83 50 80 2f 00 00 00 00 00 c7 83 54 80 2f 00 03 00 00 00")
    branch("jmp", "return", "0f ae f0 48 8b 83 08 70 2e 00 c7 40 08 03 00 00 00 89 f0")

    mark("stop")
    branch("jb", "empty", "8b 45 00 83 f8 01")
    branch("ja", "empty", "83 f8 02")
    branch("jb", "free", "c7 45 00 00 00 00 00")  # MOV preserves CMP flags.
    mark("drop")
    # If command completion is uncertain, preserve the reservation.
    branch("jne", "quarantine", "48 83 bb 48 80 2f 00 00")
    branch("je", "quarantine", "b9 0a 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    mark("free")
    branch("je", "unlock", "8b 4d 04 85 c9")
    put("ff c9 0f ab 8b 28 f0 2e 00")
    mark("unlock")
    branch("jmp", "empty", "c6 83 24 f0 2e 00 00")
    mark("quarantine")
    put("c7 45 00 0d 00 00 00")
    mark("empty")
    put("31 c0")
    mark("return")
    put("48 83 c4 28 41 5f 41 5e 41 5d 41 5c 5f 5e 5d 5b c3")

    for pos, target in offsets:
        body[pos : pos + 4] = (labels[target] - pos - 4).to_bytes(
            4, "little", signed=True
        )
    return bytes(body)
