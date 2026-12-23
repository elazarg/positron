"""Rehearse the freestanding I2C HID class driver against exact bus scripts."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from struct import pack

from tools import build_x86, kloc, portable, x86_media

from . import corpus

ROOT = build_x86.ROOT
CORE = ROOT / "gate/x86/i2c_pad"
HERE = Path(__file__).parent
# Independent encoding for a packed single-contact pad with Y before X,
# no byte alignment, five-bit contact ID and an extended feature number.
PACKED = bytes.fromhex("""
05 0d 09 05 a1 01 85 11 15 00 25 01 75 01 95 01
05 09 09 01 81 02 05 0d 09 22 a1 02
09 42 09 47 95 02 81 02 09 51 75 05 95 01 25 1f 81 02
75 03 81 03 05 01 09 31 09 30 75 0c 95 02 26 ff 0f 81 02 c0
05 0d 09 54 75 04 95 01 25 01 81 02 75 01 81 03 c0
09 0e a1 01 85 12 09 52 75 08 95 01 25 0a b1 02 c0
""")
# Endpoint registers and maximum read lengths are model inputs. The first
# two report descriptors are exact hardware observations.
PROFILES = {
    "thinkpad": (0x31, 0x101, 0x123, 0x234, 48, 4, 3648, 2112, 16),
    "predator": (0x20, 0x21, 0x22, 0x23, 64, 4, 1236, 896, 5),
    "packed": (0x320, 0x54, 0x76, 0x61, 9, 18, 4095, 4095, 29),
}


def descriptor(name):
    if name == "packed":
        return PACKED
    raw = bytes.fromhex((HERE / "pads" / (name + ".hex")).read_text())
    expected = (
        corpus.THINKPAD_SHA256
        if name == "thinkpad"
        else json.loads(corpus.PUBLISHED.read_text())["device"][
            "report_descriptor_sha256"
        ]
    )
    if sha256(raw).hexdigest() != expected:
        raise ValueError("Unrecognized report descriptor")
    return raw


def packet(
    name,
    x=0,
    y=0,
    *,
    active=True,
    button=False,
    confident=True,
    count=None,
    identifier=None,
):
    if count is None:
        count = int(active)
    if identifier is None:
        identifier = PROFILES[name][-1]
    if name == "packed":
        bits = (
            button
            | (active << 1)
            | (confident << 2)
            | identifier << 3
            | y << 11
            | x << 23
            | count << 35
        )
        report = b"\x11" + bits.to_bytes(5, "little")
    else:
        report = pack(
            "<BBHH22xBB",
            3,
            confident | (active << 1) | identifier << 2,
            x,
            y,
            count,
            button,
        )
    return pack("<H", len(report) + 2) + report


def transcript(name, *, descriptor_register=None):
    reg, report, command, data, maximum, mode, xmax, ymax, _ = PROFILES[name]
    if descriptor_register is not None:
        reg = descriptor_register
    raw = descriptor(name)
    desc = pack(
        "<15H",
        30,
        256,
        len(raw),
        report,
        0x17,
        maximum,
        0,
        0,
        command,
        data,
        0,
        0,
        0,
        0,
        0,
    )

    def feature(opcode, number):
        return (
            pack("<HBB", command, 0x30 | min(number, 15), opcode)
            + (bytes([number]) if number >= 15 else b"")
            + pack("<H", data)
        )

    def get(v, number=mode):
        return feature(2, number), bytes([4, 0, number, v])

    def put(v, number=mode):
        return feature(3, number) + bytes([4, 0, number, v]), b""

    script = [
        (pack("<H", reg), desc),
        (pack("<H", report), raw),
        get(0),
        put(3),
        get(3),
    ]
    if name != "packed":
        script.extend([get(0x80, 6), put(0x83, 6), get(0x83, 6)])

    def stroke(dx, dy):
        x, y = xmax * 3 // 4, ymax * 3 // 4
        return [
            packet(name, x, y),
            packet(name, x - dx, y - dy),
            packet(name, active=False),
        ]

    batches = [
        stroke(round(170 * xmax / 1280), round(190 * ymax / 1280)),
        [packet(name, 300, 200), packet(name, active=False)],
        stroke(round(220 * xmax / 1280), 0),
        [packet(name, active=False, button=True), packet(name, active=False)],
    ]
    for batch in batches:
        for sample in batch:
            script.append((b"", sample.ljust(maximum, b"\xa5")))
    if name != "packed":
        script.extend([put(0x80, 6), get(0x80, 6)])
    script.extend([put(0), get(0)])
    return reg, script, list(map(len, batches))


def header(name, *, descriptor_register=None):
    reg, script, batches = transcript(name, descriptor_register=descriptor_register)

    def values(data):
        return ",".join(map(str, data))

    lines = [
        f"#define REGISTER {reg}",
        "static const unsigned batches[]={" + values(batches) + "};",
        "struct operation { unsigned out, in; const u8 *data; };",
        "static const struct operation script[]={",
    ]
    for out, inc in script:
        lines.append(
            f"{{{len(out)},{len(inc)},(const u8[]){{" + values(out + inc) + "}},"
        )
    return ("\n".join(lines) + "\n};\n").encode()


def sources(name):
    files = portable.workspace_units(portable.inputs())
    files["pins.c"] = portable._pins(b"", b"")
    for path in [
        CORE / "pad.h",
        CORE / "pad.c",
        CORE / "layout.c",
        HERE / "pad_vm.c",
        HERE / "pad_model.h",
    ]:
        files[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    files["bench/hid/packets.h"] = header(name)
    return files


def size(files):
    return sum(kloc.native_lines(files.items()).values())


def image(name):
    files = sources(name)
    lines = size(files)
    if lines > kloc.BUDGETS["stage1"]:
        raise ValueError(f"Too large: {lines}")
    app = portable._compile(
        files, entry="fixture_main", included=("gate/x86/portable/main.c",)
    )
    return x86_media.build(app), {
        "lines": lines,
        "core": {
            k: sha256(v).hexdigest() for k, v in files.items() if "/i2c_pad/" in k
        },
        "transactions": len(transcript(name)[1]),
        "efi": sha256(app).hexdigest(),
        "descriptor": sha256(descriptor(name)).hexdigest(),
        "script": sha256(header(name)).hexdigest(),
    }


def exercise(raw, accel, out):
    from bench.portable_boot.guest import guest
    from bench.portable_boot.observe import WHITE, Screen, wait

    with guest(raw, accel, 1024, 768, keyboard="usb") as vm:
        wait(vm.capture, Screen.home, "map", 35)
        vm.press("esc", "s", "u", "n", "esc")
        wait(vm.capture, Screen.home, "back to map")
        vm.press("f5")

        def arrow(s, x, y):
            # Match the complete triangular arrow including its outline.
            for y0 in range(y - 3, y + 4):
                for x0 in range(x - 3, x + 4):
                    if all(
                        s.pixels[at : at + 3]
                        == bytes.fromhex(
                            "071521" if j in (0, i // 2) or i == 12 else WHITE
                        )
                        for i in range(13)
                        for j in range(i // 2 + 1)
                        for at in [3 * ((s.top + y0 + i) * s.width + s.left + x0 + j)]
                    ):
                        return (x0, y0)
            return None

        first = wait(
            vm.capture,
            lambda s: (
                s.card(2, "INPUT RECEIVED")
                and arrow(s, 310, 110)
                and s.selected("Ready offline")
            ),
            "move and lift",
        )
        vm.press("f6")
        initial = arrow(first, 310, 110)
        wait(
            vm.capture,
            lambda s: s.selected("PROCESSOR") and arrow(s, 310, 110) == initial,
            "tap",
        )
        vm.press("f7")
        second = wait(
            vm.capture,
            lambda s: s.selected("PROCESSOR") and arrow(s, 90, 110),
            "second stroke",
        )
        final = arrow(second, 90, 110)
        vm.press("f8")
        wait(
            vm.capture,
            lambda s: s.selected("BLUETOOTH") and arrow(s, 90, 110) == final,
            "button",
        )
        if out:
            vm.save(out)
        vm.press("f9")
        wait(
            vm.capture,
            lambda s: s.card(2, "INPUT SERVICE") and s.selected("BLUETOOTH"),
            "restore mode",
        )
        vm.press("esc", "r", "i", "s", "e")
        wait(vm.capture, lambda s: s.note("sunrise "), "retained note")
        vm.no_writes(raw)
    return {
        "accelerator": accel,
        "after_lift": [initial, final],
        "tap": "PROCESSOR",
        "button": "BLUETOOTH",
        "restored": True,
        "draft": "sunrise",
        "disk_writes_or_discards": 0,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    args.out.mkdir()
    results = {}
    for name in PROFILES:
        raw, record = image(name)
        record["runs"] = []
        for accel in ("kvm", "tcg"):
            print(name, accel, flush=True)
            record["runs"].append(
                exercise(
                    raw, accel, args.out / (name + ".png") if accel == "kvm" else None
                )
            )
        record["screen"] = sha256((args.out / (name + ".png")).read_bytes()).hexdigest()
        results[name] = record
    (args.out / "runs.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
