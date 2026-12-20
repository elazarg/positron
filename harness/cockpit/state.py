"""Map authenticated measurements to a public dashboard snapshot."""

import time

from harness import x86_ble as ble
from harness import x86_touch as touch

ERRORS = {
    1: "Keyboard controller busy",
    2: "No PS/2 acknowledgement",
    3: "PCI function absent",
    4: "Controller not ready",
    5: "HID descriptor rejected",
    6: "PS/2 requested resend",
    7: "PCI memory disabled",
    8: "Unsupported address range",
    9: "No register address",
    10: "I²C controller asleep",
}


def item(device, name, detail, state):
    return {"id": device, "name": name, "detail": detail, "state": state}


def pci(value):
    return (
        f"{value & 65535:04X}:{value >> 16:04X}"
        if value not in (0, 0xFFFFFFFF)
        else "Unknown"
    )


def desktop(pad, *, version, thinkpad=False):
    if thinkpad and pad:
        raise ValueError("No Predator touchpad on the ThinkPad profile")
    hardware = [
        item("ble", "Bluetooth", "Paired control", "active"),
        item("cpu", "Processor", "x86-64", "active"),
        item(
            "usb", "Wired mouse", "Starting", "detected" if not thinkpad else "unknown"
        ),
        item("keys", "Keyboard", "Esc for typing", "active"),
        item(
            "display",
            "Display",
            "1080-row viewport" if thinkpad else "1920 x 1080",
            "active",
        ),
        item(
            "wifi",
            "Wi-Fi",
            "Intel CNVi / offline" if thinkpad else "9560 FW on USB / offline",
            "detected",
        ),
        item(
            "i2c",
            "I2C host",
            "Touchpad on bus 1" if pad else "No touchpad report",
            "active" if pad else "unknown",
        ),
        item("pad", "Touchpad", "Starting", "detected" if pad else "unknown"),
    ]
    return {
        "desktop": True,
        "version": version,
        "generation": 13,
        "target": "ThinkPad" if thinkpad else "Predator",
        "model": "X1 Carbon Gen 12" if thinkpad else "Acer PH315-52",
        "hardware": hardware,
        "link": "idle",
        "now": "Dashboard ready",
        "detail": "Running locally from memory",
        "next": None,
        "beliefs": [
            {
                "state": "confirmed",
                "title": "Signed dashboard",
                "detail": "Ctrl Alt Del ends remote control",
            }
        ],
    }


def view(header, revision, pad, descriptor=None):
    """Project approved public fields only. Never return raw diagnostics or typed input."""
    version, source, _, *words = ble.DIAGNOSTICS.unpack_from(header)
    if version.to_bytes(4, "little") not in ble.PAD_VERSIONS:
        raise ValueError("Wrong diagnostic page")
    usb, wifi = pci(words[0]), pci(words[3])
    radios = f"8087:{words[6]:04X}"
    buses = [x for x in pad["controllers"] if x != "FFFF:FFFF"]
    names = " / ".join(pad["names"][:2]) or "No firmware ID"
    known = bool(pad["ready"] and descriptor)
    tracking = pad["mode"] in (3, 4)
    reports = pad["packets"]
    fault = pad["error"]
    failure = ERRORS.get(
        fault, "I²C timeout" if fault & 0x80000000 else "I²C transfer aborted"
    )
    pad_name = (
        ("Synaptics " + descriptor if descriptor == "06CB:CD41" else descriptor)
        if known
        else "PS/2 auxiliary"
        if pad["mode"] == 3
        else names
    )
    hardware = [
        item("cpu", "Processor", "x86-64 · native runtime", "active"),
        item("usb", "USB host", usb + " · xHCI", "active"),
        item("ble", "Bluetooth", radios + " · verified", "active"),
        item(
            "wifi",
            "Wi-Fi",
            wifi
            + (" · Awaiting report" if revision["generation"] >= 13 else " · PCI only"),
            "detected" if wifi != "Unknown" else "unknown",
        ),
        item("keys", "Keyboard", "i8042 · local takeover", "detected"),
        item("display", "Display", "GOP · boot framebuffer", "detected"),
        item(
            "i2c",
            "I²C host",
            " / ".join(buses) or "No function",
            "active" if known else "detected" if buses else "unknown",
        ),
        item(
            "pad",
            "Touchpad",
            pad_name,
            "fault"
            if fault
            else "active"
            if tracking and (reports or known)
            else "detected"
            if known
            else "uncertain",
        ),
    ]
    beliefs = [
        {
            "title": f"Runtime {revision['generation']} replied",
            "detail": "Trial awaiting confirmation"
            if revision["trial"]
            else "Resident and running versions agree",
            "state": "confirmed",
        }
    ]
    if known:
        beliefs.append(
            {
                "title": "HID device identified",
                "detail": f"{descriptor} on I²C {pad['bus']}",
                "state": "confirmed",
            }
        )
    elif pad["mode"] == 3:
        beliefs.append(
            {
                "title": "PS/2 stream enabled",
                "detail": "The auxiliary port acknowledged startup",
                "state": "confirmed",
            }
        )
    else:
        beliefs.append(
            {
                "title": "Touchpad identity open",
                "detail": names + " · firmware hints",
                "state": "uncertain",
            }
        )
    beliefs.append(
        {
            "title": failure
            if fault
            else "Pointer reports"
            if reports
            else "Motion unverified",
            "detail": f"{reports} decoded · {pad['polls']} I²C polls"
            if not fault
            else f"Last device error 0x{fault:08X}",
            "state": "fault" if fault else "confirmed" if reports else "uncertain",
        }
    )
    return {
        "sampled_at": time.time(),
        "generation": revision["generation"],
        "trial": bool(revision["trial"]),
        "hardware": hardware,
        "beliefs": beliefs,
        "source": source.decode("ascii"),
        "tables": pad["tables"],
        "now": failure
        if fault
        else "Tracking local input"
        if tracking
        else "Watching hardware state",
        "next": "Verify the next signed driver"
        if fault
        else "Check for new reports"
        if tracking
        else "Wait for controller action",
        "detail": f"{len(buses)} I²C functions · {pad['tables']} ACPI tables",
        "focus": None if revision["generation"] >= 11 else "pad",
    }


async def pad_descriptor(op, device):
    """Verify the already identified Predator touchpad before a handoff."""
    if (device["bus"], device["device"], device["ready"]) != (1, 44, 1):
        raise ValueError("Start and verify Synaptics HID on I2C 1 first")
    descriptor = (await op.request(offset=3)).data
    if (
        len(descriptor) != 30
        or descriptor[20:24] != bytes.fromhex("cb0641cd")
        or descriptor[10:12] != b"\x40\0"
    ):
        raise ValueError("Unexpected HID device or report size")
    return descriptor


async def bind_pad(op, descriptor, generation):
    """Give the new dashboard the same measured pad and input mode."""
    await op.request(12, 8, descriptor)
    if generation >= 10:
        await op.request(12, 15, b"\x03")


async def snapshot(op):
    if (await op.request()).data not in ble.PAD_VERSIONS:
        raise ValueError("Expected a live receiver")
    header = (await op.request(offset=1)).data
    revision = await touch.revision(op)
    pad = await touch.sample(op)
    device = None
    if pad["ready"]:
        data = (await op.request(offset=3)).data
        device = f"{int.from_bytes(data[20:22], 'little'):04X}:{int.from_bytes(data[22:24], 'little'):04X}"
    return view(header, revision, pad, device)
