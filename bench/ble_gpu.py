"""Optional one-pixel bridge from a paused POSITRON terminal to the ThinkPad render node."""

import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path

from bench import gpu_once
from harness import ble_monitor, x86_ble as ble

# Known wide terminal, paused just before its keyboard instruction. No code generator.
PROGRAM = "8e8e52767dfe2ed5e9928a5ad9a3f3b609c9e85435a2f040df4ca9e54b1231c0"
TERMINAL = (PROGRAM, 321, 3156)
SCRATCH = 0x9ff0
# Trial 1. Set r0 to 1, store into private scratch and fall off the end.
FAULT = bytes.fromhex("01 00 01 00  08 01 f0 9f")
# Trial 2. Load that byte, jump to yield if nonzero. Else return 0xff61ddeb.
COLOR = bytes.fromhex("07 01 f0 9f  09 00 05 00  01 00 61 ff  0c 00 10 00  02 00 eb dd  0f 00 00 00")


def paused(state, info, expected, prior):
    gpu_once.check(info and info.get("trial_pending") is False and not state.staged
                   and (info["program_sha256"], state.pc, state.size) == prior
                   and state.next == expected and state.state == "yielded",
                   "Expected the known paused terminal and exact NEXT")


async def exercise(link, key, expected, prior=TERMINAL):
    op = ble.Operator(link, key)
    initial, start = await ble_monitor.sample(op)
    paused(initial, start, expected, prior)
    gpu_once.check(await op.read(SCRATCH, 1) == b"\0", "Scratch occupied")
    await op.stage(FAULT)
    await op.request(ble.TRY, data=sha256(FAULT).digest())
    recovered, fault = await ble_monitor.sample(op)
    paused(recovered, fault, expected + 3, prior)
    gpu_once.check(fault["last_trial"] == "fault" and fault["last_fault_pc"] == 2
                   and fault["vm_faults"] == start["vm_faults"] + 1
                   and recovered.value == initial.value, "Fault recovery inconclusive")
    await op.stage(COLOR)
    trial = await op.request(ble.TRY, data=sha256(COLOR).digest())
    candidate = await op.program()
    gpu_once.check(candidate.pending and candidate.digest == sha256(COLOR).digest()
                   and trial.state == "yielded" and trial.pc == 6 and trial.value == op.state.value
                   and trial.receipt == op.state.receipt and op.state.next == expected + 5,
                   "Unverified color trial")
    await op.request(ble.ABORT)
    gpu_once.check(await op.read(SCRATCH, 1) == b"\0", "Trial leaked into terminal")
    final, end = await ble_monitor.sample(op)
    paused(final, end, expected + 7, prior)
    gpu_once.check(final.value == initial.value and end["last_trial"] == "aborted"
                   and end["vm_faults"] == fault["vm_faults"], "Terminal changed")
    pixel = trial.value.to_bytes(4, "little")
    gpu_once.check(pixel == gpu_once.CYAN, "Color did not qualify")
    return dict(loader=start["source"], initial_next=expected, final_next=final.next,
                vm_faults=[start["vm_faults"], end["vm_faults"]], fault_pc=fault["last_fault_pc"],
                trial_results=[fault["last_trial"], end["last_trial"]], scratch_restored=True,
                prior_sha256=prior[0], still_paused=True, pixel_le=pixel.hex(),
                retries=op.retries)


def simulate(accel):
    from bench.ble_usb import boot
    from bench.x86_ble import Peer, panel

    with boot(accel) as (radio, capture, press):
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))

        async def run():
            op = ble.Operator(peer, key)
            await op.request()
            # Stand in for the paused terminal with a single keyboard instruction.
            code = bytes.fromhex("11 00 00 00")
            await op.install(code)
            state = await op.request(ble.RUN)
            gpu_once.check(state.state == "waiting", "Expected an input wait")
            press("esc")
            return await exercise(peer, key, state.next, (sha256(code).hexdigest(), 0, 4))

        return dict(accel=accel, simulated=asyncio.run(run()))


async def physical(path, expected):
    with ble.key_session(path) as key:
        link = ble.Bluetooth(None)
        try:
            await link.reconnect()
            return await exercise(link, key, expected)
        finally:
            await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--at", type=int, help="current authenticated NEXT")
    parser.add_argument("--accel", choices=("tcg", "kvm"))
    parser.add_argument("--physical-gpu", action="store_true")
    args = parser.parse_args()
    if args.key_file is None and args.at is None:
        report = simulate(args.accel or "tcg")
        result = report["simulated"]
    elif args.key_file and args.at and not args.accel:
        try:
            result = asyncio.run(physical(args.key_file, args.at))
        except (OSError, EOFError, RuntimeError, ValueError):
            parser.exit(1, "No GPU dispatch. Inspect the authenticated terminal state.\n")
        report = dict(predator=result)
    else:
        parser.error("Choose QEMU or specify a key file and exact NEXT")
    pixel = bytes.fromhex(result["pixel_le"])
    report["gpu_hex"] = gpu_once.packet(pixel).hex()
    if args.physical_gpu:
        report["thinkpad"] = gpu_once.trial(False, pixel)
    print(json.dumps(report, indent=2))
