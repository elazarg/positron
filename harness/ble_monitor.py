"""Monitor the POSITRON operator link or draw the hardware map on the target."""

import argparse
import asyncio
import json
import struct
import time
from pathlib import Path

from harness import ble_monitor_screen as ui
from harness import x86_ble as ble

PROBE = Path(__file__).resolve().parents[1] / "gate/x86/ble/map.seed"
VERSION_1 = struct.pack("<I", 1)
VERSION = ble.TRIAL_VERSION
FIRMWARE = ("already running", "BT0", "BT16", "BTAX")


def unpack_health(data):
    program = {}
    if data[:4] in ble.TRIAL_VERSIONS:
        info = ble.program_info(data)
        program = dict(trial_pending=info.pending, last_trial=info.last_trial,
                       program_sha256=info.digest.hex())
    elif len(data) != ble.DIAGNOSTICS.size or data[:4] != VERSION_1:
        raise ValueError("Unrecognized diagnostic report")
    _, source, phase, *words = ble.DIAGNOSTICS.unpack_from(data)
    product, buffers, firmware, retries, connections, faults, fault_pc = words[6:]
    if firmware >= len(FIRMWARE):
        raise ValueError("Unknown firmware selection")
    return {
        "source": source.decode("ascii"),
        "phase": phase.rstrip(b"\0").decode("ascii"),
        "pci": [words[:3], words[3:6]],
        "bluetooth_usb": f"8087:{product:04X}",
        "usb_buffers": buffers,
        "firmware": FIRMWARE[firmware],
        "usb_retries": retries,
        "connections": connections,
        "vm_faults": faults,
        "last_fault_pc": fault_pc if faults else None,
        **program,
    }


async def sample(op):
    state = await op.request()
    if state.data in (VERSION_1, *ble.TRIAL_VERSIONS):
        version = state.data
        state = await op.request(offset=1)
        if state.data[:4] != version:
            raise ValueError("Diagnostic version changed")
        return state, unpack_health(state.data)
    if state.data:
        raise ValueError("Unsupported status extension")
    return state, None


async def probe(op):
    """Read the six whitelisted identity words using only the result register."""
    await op.install(ble.assemble(PROBE.read_text()))
    values = []
    for i in range(6):
        step = await op.request(ble.RUN)
        if step.state != ("halted" if i == 5 else "yielded"):
            raise ValueError("PCI probe did not return all six words")
        values.append(step.value)
    return [values[:3], values[3:]]


def scratch_program(length, clear=False):
    """Report only empty/busy. Never send earlier RAM contents over Bluetooth."""
    if not 0 < length <= 4096 or ui.BASE + length > 65536:
        raise ValueError("Invalid map size")
    return ble.assemble(f"""
        set r1 {ui.BASE}
        set r2 {length}
        set r3 1
        loop:
        {"store r0 r1 0" if clear else ""}
        load r4 r1 0
        jnz r4 busy
        addi r1 r1 1
        sub r2 r3
        jnz r2 loop
        halt
        busy:
        set r0 1
        halt
    """)


async def scratch(op, length, clear=False):
    await op.install(scratch_program(length, clear))
    result = await op.request(ble.RUN)
    if result.state != "halted" or result.value:
        raise ValueError("Canvas workspace is not empty")


async def draw(op, state, health, replace_at=None):
    if health and health.get("trial_pending"):
        raise ValueError("Finish the current program trial first")
    if state.staged:
        raise ValueError("A pending upload occupies the staging area")
    if replace_at is None:
        if state.state != "empty":
            raise ValueError("Expected an empty program slot")
    elif state.state != "halted" or state.next != replace_at:
        raise ValueError("Expected the specified halted program")
    pci = health["pci"] if health else await probe(op)
    code, tiles = ui.screen(pci[0][0], pci[1][0])
    await scratch(op, len(tiles))
    try:
        await op.write(ui.BASE, tiles)
        await op.install(code)
        for slices in range(1, 9):
            result = await op.request(ble.RUN)
            if result.state == "halted":
                break
            if result.state != "yielded":
                raise ValueError("Canvas program failed")
        else:
            raise ValueError("Canvas did not finish within eight slices")
    finally:
        if op.state is None:
            raise ConnectionError("Unconfirmed transfer. Check the canvas workspace before resuming.")
        await scratch(op, len(tiles), clear=True)
        await scratch(op, len(tiles))
    return {
        "usb": [f"{word:08X}" for word in pci[0]],
        "wifi": [f"{word:08X}" for word in pci[1]],
        "program_bytes": len(code),
        "tile_bytes": len(tiles),
        "slices": slices,
        "workspace_cleared": True,
        "final_next": op.state.next,
    }


def summary(state, health):
    report = {
        "state": state.state, "pc": state.pc, "next": state.next,
        "code_bytes": state.size, "staged_bytes": state.staged,
    }
    if health is None:
        report["diagnostics"] = "unavailable on this loader"
    else:
        report.update(health)
        report["pci"] = [[f"{word:08X}" for word in row] for row in health["pci"]]
    return report


async def main(args):
    link = ble.Bluetooth(args.address)
    op = ble.Operator(link, ble.private_key(args.key_file))
    start = time.monotonic()
    try:
        await link.reconnect()
        state, health = await sample(op)
        if args.draw:
            report = await draw(op, state, health, args.replace_halted_at)
            before = op.state
            await link.reconnect()
            state, health = await sample(op)
            if state.next != before.next or state.receipt != before.receipt:
                raise ValueError("Last command changed across reconnect")
            report.update(verified_reconnect=True, automatic_retries=op.retries,
                          seconds=round(time.monotonic() - start, 3))
            print(json.dumps(report, indent=2))
        else:
            while True:
                print(json.dumps(summary(state, health)), flush=True)
                if not args.watch:
                    break
                await asyncio.sleep(2)
                state, health = await sample(op)
    finally:
        await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-file", required=True, type=Path, help="saved private boot session")
    parser.add_argument("--address", help="select one Bluetooth target")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--watch", action="store_true", help="sample status every two seconds until Ctrl-C")
    mode.add_argument("--draw", action="store_true", help="install the map in a disposable program slot")
    parser.add_argument("--replace-halted-at", type=int, metavar="NEXT",
                        help="replace a known disposable halted program with this NEXT")
    args = parser.parse_args()
    if args.replace_halted_at is not None and not args.draw:
        parser.error("--replace-halted-at requires --draw")
    try:
        asyncio.run(main(args))
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Monitor stopped. {exc}\n")
