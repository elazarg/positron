"""Single live experiment on the db35776 Predator receiver.

Literal x64 bytes. Only the four-byte relative branch distances are filled in.
No assembler, compiler, dynamic symbol selection, or device-supplied code.

Microsoft ABI: EAX mouse(RCX receiver, EDX operation, R8 state[16]).
Call the byte following MUS1. Operations: 1 arm, 2 tick, 0 release.
State words 0..3 are phase, root port, packed VID/PID, report count.
The remaining words belong to this driver. A result with bit 31 set carries
three boot-mouse bytes, least significant first. Keep those bytes local.
"""


def mouse_bytes():
    body = bytearray(b"MUS1")
    labels = {}
    offsets = []

    def put(data):
        body.extend(bytes.fromhex(data))

    def mark(label):
        labels[label] = len(body)

    def rel(opcode, label):
        put(opcode)
        offsets.append((len(body), label))
        put("00 00 00 00")

    # Save nonvolatiles and leave Windows call space below an aligned stack.
    # RBX = installed EFI base, RBP = state, R12 = port 1 register,
    # R13 = xHCI context stride. The receiver owns all DMA storage.
    put("53 55 56 57 41 54 41 55 41 56 41 57 48 83 ec 28")
    put("48 89 cb 4c 89 c5")
    put("4c 8b a3 18 70 2e 00 49 81 c4 00 04 00 00")
    put("44 8b ab 00 70 2e 00")
    put("85 d2")
    rel("0f 84", "stop")
    put("83 fa 01")
    rel("0f 85", "tick")

    # Arm only the already measured Intel host. Slot 1's live output
    # context must still name root port 14. Slot 2 must not be in use.
    put("83 7d 00 01")
    rel("0f 84", "empty")
    put("83 7d 00 02")
    rel("0f 84", "empty")
    put("48 89 ef 31 c0 b9 10 00 00 00 fc f3 ab")
    put("c7 45 00 03 00 00 00")
    put("81 bb 8c 20 01 00 86 80 6d a3")
    rel("0f 85", "empty")
    put("83 bb 04 70 2e 00 01")
    rel("0f 85", "empty")
    put("80 bb 06 60 2e 00 0e")
    rel("0f 85", "empty")
    put("80 bb 58 70 2e 00 02")
    rel("0f 82", "empty")
    put("80 bb 5b 70 2e 00 0e")
    rel("0f 82", "empty")
    put("80 bb 5b 70 2e 00 20")
    rel("0f 87", "empty")
    put("41 83 fd 20")
    rel("0f 84", "stride")
    put("41 83 fd 40")
    rel("0f 85", "empty")
    mark("stride")
    put("80 bb 24 f0 2e 00 00")
    rel("0f 85", "empty")
    put("83 bb 54 80 2f 00 00")
    rel("0f 85", "empty")
    put("48 83 bb 48 80 2f 00 00")
    rel("0f 85", "empty")
    put("c6 83 24 f0 2e 00 01 c7 45 00 01 00 00 00")

    mark("tick")
    put("83 7d 00 02")
    rel("0f 84", "active")
    put("83 7d 00 01")
    rel("0f 85", "empty")

    # First scan: only already enabled low/full speed devices. Later
    # scans: one new port (before port reset its speed may be unknown).
    # Never choose the radio or a recognized high/super speed device.
    put("4c 89 e7 31 c9 31 d2 31 f6")
    mark("scan")
    put("83 f9 0d")
    rel("0f 84", "advance")
    put("8b 07 a8 01")
    rel("0f 84", "advance")
    put("41 89 c0 c1 e8 0a 83 e0 0f 83 f8 02")
    rel("0f 87", "advance")
    put("0f ab ca 85 c0")
    rel("0f 84", "advance")
    put("41 f6 c0 02")
    rel("0f 84", "advance")
    put("0f ab ce")
    mark("advance")
    put("48 83 c7 10 ff c1 3a 8b 5b 70 2e 00")
    rel("0f 82", "scan")
    put("83 7d 3c 00")
    rel("0f 84", "first")
    put("8b 75 10 f7 d6 21 d6")
    mark("first")
    put("89 55 10 c7 45 3c 01 00 00 00 85 f6")
    rel("0f 84", "empty")
    put("8d 46 ff 85 f0")
    rel("0f 85", "empty")
    put("0f bc ce 8d 41 01 89 45 04 c1 e1 04 49 01 cc")
    put("c7 45 28 08 00 00 00")  # Default control endpoint MPS 8.
    put("48 6b 8b 28 21 01 00 64 48 8d 83 c0 dc 00 00 ff d0")
    mark("reset")
    put("c7 45 00 04 00 00 00")
    put("41 8b 04 24 a8 01")
    rel("0f 84", "free")
    put("c1 e8 0a 83 e0 0f 83 f8 02")
    rel("0f 87", "free")
    put("41 c7 04 24 10 02 00 00")
    put("48 6b 8b 28 21 01 00 50 48 8d 83 c0 dc 00 00 ff d0")
    put("45 8b 34 24 44 89 f0 83 e0 13 83 f8 03")
    rel("0f 85", "free")
    put("41 c1 ee 0a 41 83 e6 0f 41 8d 46 ff 83 f8 01")
    rel("0f 87", "free")
    put("44 89 75 14")

    # Reset ONLY the second slot's device, input context, indices and
    # five rings [2f0000,2f8000). The radio has entirely separate rings.
    put("48 8d bb 00 00 2f 00 31 c0 b9 00 10 00 00 f3 48 ab")
    put("c7 45 00 05 00 00 00")
    put("b9 09 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    rel("0f 84", "quarantine")
    put("48 8d 83 00 00 2f 00 48 89 83 50 70 2e 00")
    put("48 8d bb 00 10 2f 00 c7 47 04 03 00 00 00")
    put("44 89 f0 c1 e0 14 0d 00 00 00 08 42 89 04 2f")
    put("8b 45 04 c1 e0 10 42 89 44 2f 04")
    put("4a 8d 14 6f 8b 45 28 89 42 10 c1 e0 10 83 c8 26 89 42 04")
    put("48 8d 83 01 40 2f 00 48 89 42 08")
    put("c7 45 00 06 00 00 00")
    put("b9 0b 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    rel("0f 84", "drop")
    put("48 6b 8b 28 21 01 00 0a 48 8d 83 c0 dc 00 00 ff d0")

    # Ask for just eight bytes first. If full speed advertises a larger
    # EP0 packet, disable and re-address once with that packet size.
    put("c7 45 00 07 00 00 00 48 8d b3 00 c0 6f 00")
    put("b9 80 06 00 01 ba 08 00 00 00 48 8d 83 d0 fc 00 00 ff d0 85 c0")
    rel("0f 84", "drop")
    put("66 81 3e 12 01")
    rel("0f 85", "drop")
    put("0f b6 46 07 3b 45 28")
    rel("0f 84", "device")
    put("41 83 fe 01")
    rel("0f 85", "drop")
    put("83 7d 28 08")
    rel("0f 85", "drop")
    put("8d 48 ff 85 c1")
    rel("0f 85", "drop")
    put("83 e9 0f 83 f9 30")
    rel("0f 87", "drop")
    put("89 45 28 b9 0a 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    rel("0f 84", "quarantine")
    rel("e9", "reset")

    mark("device")
    put("b9 80 06 00 01 ba 12 00 00 00 48 8d 83 d0 fc 00 00 ff d0 85 c0")
    rel("0f 84", "drop")
    put("66 81 3e 12 01")
    rel("0f 85", "drop")
    put("8b 46 08 89 45 08")
    put("b9 80 06 00 02 ba 09 00 00 00 48 8d 83 d0 fc 00 00 ff d0 85 c0")
    rel("0f 84", "drop")
    put("44 0f b7 7e 02 41 8d 47 de 3d de 01 00 00")
    rel("0f 87", "drop")
    put("b9 80 06 00 02 44 89 fa 48 8d 83 d0 fc 00 00 ff d0 85 c0")
    rel("0f 84", "drop")

    # Config header (9), interface zero alt zero (9), HID (9),
    # interrupt IN EP 81 (7). No other interface can feed input here.
    put("c7 45 00 08 00 00 00 66 81 3e 09 02")
    rel("0f 85", "drop")
    put("66 44 39 7e 02")
    rel("0f 85", "drop")
    put("80 7e 04 00")
    rel("0f 84", "drop")
    put("0f b6 46 05 89 45 1c 85 c0")
    rel("0f 84", "drop")
    put("81 7e 09 09 04 00 00")
    rel("0f 85", "drop")
    put("81 7e 0d 01 03 01 02")
    rel("0f 85", "drop")
    put("66 81 7e 12 09 21")
    rel("0f 85", "drop")
    put("81 7e 1b 07 05 81 03")
    rel("0f 85", "drop")
    put("0f b7 56 1f 8d 42 fd 83 f8 3d")
    rel("0f 87", "drop")
    put("41 83 fe 02")
    rel("0f 85", "interval")
    put("83 fa 08")
    rel("0f 87", "drop")
    mark("interval")
    put("89 55 18 0f b6 46 21 0f bd c0")
    rel("0f 84", "drop")
    put("83 c0 03 89 45 2c c1 e0 10")

    # Configure slot + DCI 3. Set Max ESIT payload and average TRB size.
    put("c7 45 00 09 00 00 00 c7 47 04 09 00 00 00")
    put("42 81 0c 2f 00 00 00 10")
    put("4a 8d 0c af 89 01 89 d0 c1 e0 10 09 d0 89 41 10")
    put("c1 e2 10 83 ca 3e 89 51 04")
    put("48 8d 83 01 60 2f 00 48 89 41 08")
    put("b9 0c 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    rel("0f 84", "drop")
    put("8b 4d 1c c1 e1 10 81 c9 00 09 00 00 31 d2")
    put("48 8d 83 d0 fc 00 00 ff d0 85 c0")
    rel("0f 84", "drop")
    # SET_PROTOCOL(BOOT), interface 0. No output reports.
    put("c7 45 00 0a 00 00 00 b9 21 0b 00 00 31 d2")
    put("48 8d 83 d0 fc 00 00 ff d0 85 c0")
    rel("0f 84", "drop")
    put("c7 45 00 02 00 00 00 31 f6")
    rel("e9", "queue")

    # Completion is delivered by the existing poll() while the radio
    # runs. Never wait for a human input event inside a runtime tick.
    mark("active")
    put("8b 45 04 ff c8 c1 e0 04 41 8b 04 04 83 e0 03 83 f8 03")
    rel("0f 85", "detached")
    put("8b 83 50 80 2f 00 85 c0")
    rel("0f 84", "empty")
    put("83 f8 01")
    rel("0f 84", "report")

    # A short packet has the same drive_event result as an error.
    # Recover the completion for this exact TD from the consumed ring.
    put("44 8b 83 28 80 2f 00 b9 00 01 00 00")
    put("4c 8d 8b 00 e0 2e 00 44 8b 55 24 41 c1 e2 04")
    put("4e 8d 94 13 00 60 2f 00")
    mark("event")
    put("41 ff c8 41 0f b6 c0 c1 e0 04 49 8d 14 01 4c 39 12")
    rel("0f 85", "older")
    put("8b 42 0c 25 00 fc 1f ff 3d 00 80 03 02")
    rel("0f 85", "older")
    put("8b 42 08 89 c2 c1 ea 18 83 fa 0d")
    rel("0f 85", "transfer")
    put("25 ff ff ff 00 8b 55 18 83 ea 03 39 d0")
    rel("0f 87", "transfer")
    rel("e9", "report")
    mark("older")
    put("ff c9")
    rel("0f 85", "event")
    mark("transfer")
    put("c7 45 00 0c 00 00 00")
    rel("e9", "drop")
    mark("detached")
    put("c7 45 00 0b 00 00 00")
    rel("e9", "drop")
    mark("report")
    put("8b b3 00 d0 6f 00 81 e6 07 ff ff 00 81 ce 00 00 00 80 ff 45 0c")

    # One outstanding TD. Publish a toggle-cycle link at entry 255 on
    # every lap. All mouse buffers reside in the permanent slot 2 area.
    mark("queue")
    put("4c 8d 83 00 60 2f 00 8b 45 20 0f b6 c8 89 4d 24")
    put("89 ca c1 e2 04 4c 01 c2 48 8d bb 00 d0 6f 00")
    put("48 89 3a 8b 7d 18 89 7a 08")
    put("89 c7 c1 ef 08 83 e7 01 83 f7 01 81 f9 fe 00 00 00")
    rel("0f 85", "publish")
    put("4c 89 42 10 c7 42 18 00 00 00 00 89 f9")
    put("81 c9 02 18 00 00 89 4a 1c ff c0")
    mark("publish")
    put("ff c0 89 45 20 81 cf 24 04 00 00 89 7a 0c")
    put("c7 83 50 80 2f 00 00 00 00 00 c7 83 54 80 2f 00 03 00 00 00")
    put("0f ae f0 48 8b 83 08 70 2e 00 c7 40 08 03 00 00 00 89 f0")
    rel("e9", "return")

    mark("stop")
    put("8b 45 00 83 f8 01")
    rel("0f 82", "empty")
    put("83 f8 02")
    rel("0f 87", "empty")
    put("c7 45 00 00 00 00 00")
    rel("0f 82", "free")  # MOV preserves the preceding CMP flags.
    mark("drop")
    # If command completion is uncertain, preserve the reservation.
    put("48 83 bb 48 80 2f 00 00")
    rel("0f 85", "quarantine")
    put("b9 0a 00 00 00 48 8d 83 40 f3 00 00 ff d0 85 c0")
    rel("0f 84", "quarantine")
    mark("free")
    put("8b 4d 04 85 c9")
    rel("0f 84", "unlock")
    put("ff c9 0f ab 8b 28 f0 2e 00")
    mark("unlock")
    put("c6 83 24 f0 2e 00 00")
    rel("e9", "empty")
    mark("quarantine")
    put("c7 45 00 0d 00 00 00")
    mark("empty")
    put("31 c0")
    mark("return")
    put("48 83 c4 28 41 5f 41 5e 41 5d 41 5c 5f 5e 5d 5b c3")

    for pos, target in offsets:
        body[pos : pos + 4] = (labels[target] - pos - 4).to_bytes(4, "little", signed=True)
    return bytes(body)
