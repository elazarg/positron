"""Transfer one simulated resource across two live gates and a partitioned Ethernet cable."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import secrets
import socket
import struct
import time

from bench.control_loop import (
    A, B, CAPSULE, CARGO, CELL, JOURNAL, MAIL, NEVER, capsule, machine, provenance, read, stage,
    transfer, wait_word, words,
)
from bench.rawnet import peer_send, peer_recv
from harness.devices.virtio_net import VirtioNet
from harness.dtb import Dtb
from harness.elf import ElfImage
from harness.protocol.schema import Priv
from harness.transcript.writer import Transcript
from harness.verbs.transcribe import TranscribingRig

READY = 14 * 8
COMPLETED = 15 * 8
MAC_PREFIX = "52:54:00:12:34:"
ETHERTYPE = b"\x88\xb5"


@dataclass
class Node:
    rig: TranscribingRig
    transcript: Transcript
    nic: VirtioNet
    cable: socket.socket
    ticket: int = 0

    def command(self, operation, *data):
        self.ticket += 1
        self.rig.poke(MAIL + 8, words(operation, *data, *([0] * (6 - len(data)))))
        self.rig.poke(MAIL, words(self.ticket))
        wait_word(self.rig, MAIL + COMPLETED, self.ticket)
        return read(self.rig, MAIL + COMPLETED + 8, 1)[0]

    def effect(self, epoch, sequence, value):
        return self.command(1, epoch, sequence, NEVER, value)

    def transmit_receipt(self, recipient):
        if self.command(2) != 1:
            raise RuntimeError("source refused to retire")
        frame = recipient.nic.mac + self.nic.mac + ETHERTYPE + self.rig.peek(MAIL + 64, 48)
        self.nic.send(frame)
        wire = peer_recv(self.cable)
        if wire != frame:
            raise RuntimeError("source wire frame differs from its release record")
        return wire

    def deliver(self, frame):
        peer_send(self.cable, frame)
        received = self.nic.receive()
        if received != frame:
            raise RuntimeError("destination NIC received different release bytes")
        return self.command(3, *struct.unpack("<6Q", received[14:]))


@contextmanager
def node(directory, identity, mission, code, entry):
    mac = MAC_PREFIX + f"{identity:02x}"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)
        args = ("-netdev", f"socket,id=n0,connect=127.0.0.1:{listener.getsockname()[1]}",
                "-device", f"virtio-net-device,netdev=n0,mac={mac}")
        with machine(directory, args, keepalive_s=None) as (rig, transcript):
            hello = rig.hello()
            cable, _ = listener.accept()
            with cable:
                cable.settimeout(5)
                length = int.from_bytes(rig.peek(hello.dtb_addr, 8)[4:], "big")
                summary = Dtb.parse(rig.peek_chunked(hello.dtb_addr, length)).summary()
                [probe] = VirtioNet.find(rig, summary)
                nic = VirtioNet(rig, probe.base, 0x81200000, 0x81204000, 0x81210000, 0x81220000)
                nic.bring_up()
                stage(rig, A, code, capsule(0, 1, 1))
                rig.poke(MAIL, bytes(17 * 8))
                # mission, node, ownership phase, world, actuator epoch, sequence, ticket, outcome
                rig.poke(JOURNAL, words(mission, identity, int(identity == 1), 0, 7, 0, 0, 0))
                rig.sysreg("mcounteren", "w", 2, hart=2)
                rig.sysreg("pmpcell", "w", A | 16, hart=2)
                rig.sysreg("pmpshared", "w", MAIL | 16, hart=2)
                rig.sysreg("pmpio", "w", JOURNAL | 16, hart=2)
                rig.run(2, entry, {"a0": A + CAPSULE, "a1": 0, "sp": A + CELL}, Priv.S)
                wait_word(rig, MAIL + READY, 1)
                # While we work on one node the other can be silent longer
                # than its entire watchdog window, even during peer startup.
                # Drain its UART and renew through the rig's read-only path.
                try:
                    with rig.inner.keepalive_while_idle():
                        yield Node(rig, transcript, nic, cable)
                finally:
                    transcript.note("federation gate lease", **rig.inner.lease_status())


def run(directory):
    directory.mkdir(parents=True, exist_ok=False)
    cargo = ElfImage.from_file(str(CARGO))
    _, code = cargo.flat()
    entry = cargo.symbols["_federate_start"]
    mission = secrets.randbits(64)
    checks = {}
    with node(directory / "source", 1, mission, code, entry) as src, node(
        directory / "destination", 2, mission, code, entry
    ) as dst:
        checks["only source can commit initially"] = (
            src.effect(7, 1, 11) == 1 and dst.effect(7, 1, 101) == 5)
        world = transfer(src.rig, code, B, 0, 2, entry_offset=entry - A, ready_offset=READY)
        src.rig.finalize(world)
        checks["source world preserved resource epoch and cursor"] = src.effect(7, 2, 22) == 1
        lost = src.transmit_receipt(dst)
        digest = hashlib.sha256(lost).hexdigest()
        loss = src.transcript.note("cable dropped release frame", sha256=digest)
        began = time.monotonic_ns()
        source_response = src.effect(7, 3, 102)
        destination_response = dst.effect(8, 3, 103)
        checks["neither can commit during partition"] = (source_response, destination_response) == (5, 5)
        partition_ns = time.monotonic_ns() - began
        retried = src.transmit_receipt(dst)
        checks["retransmission matches lost release"] = retried == lost
        send = src.transcript.note("cable forwarded retry", sha256=digest, dropped_seq=loss.seq)
        wrong_mission = bytearray(retried)
        wrong_mission[14] ^= 1
        checks["destination rejects unrelated mission"] = dst.deliver(bytes(wrong_mission)) == 5
        accepted = dst.deliver(retried)
        receive = dst.transcript.note("destination processed retry", sha256=digest, source_seq=send.seq)
        checks["destination acquired after delivery"] = accepted == 1
        checks["old epoch refused"] = dst.effect(7, 3, 104) == 2
        checks["new epoch continues sequence"] = dst.effect(8, 3, 33) == 1
        checks["duplicate release cannot rewind sequence"] = (
            dst.deliver(lost) == 5 and dst.effect(8, 3, 105) == 3)
        checks["source remains retired"] = src.effect(8, 4, 106) == 5
        source_entries = read(src.rig, JOURNAL + 64, 6)
        destination_entry = read(dst.rig, JOURNAL + 64 + 2 * 24, 3)
        terminal = [read(n.rig, JOURNAL + 16, 4) for n in (src, dst)]
        checks["exact joint effect history"] = (
            source_entries + destination_entry == (1, 7, 11, 2, 7, 22, 3, 8, 33)
            and terminal == [(2, world, 7, 2), (1, 0, 8, 3)])
        result = {
            "mission": mission, "source_world": world, "partition_observation_ns": partition_ns,
            "lost_frame_hex": lost.hex(), "source_drop_seq": loss.seq, "source_send_seq": send.seq,
            "destination_receive_seq": receive.seq, "source_entries": source_entries,
            "destination_entry": destination_entry, "terminal_states": terminal,
            "artifacts": provenance(Path(__file__).resolve()),
            "checks": checks, "ok": all(checks.values()),
        }
    (directory / "verdict.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, type=Path)
    args = parser.parse_args()
    result = run(args.workdir)
    for label, passed in result["checks"].items():
        print("PASS" if passed else "FAIL", label)
    print(args.workdir / "verdict.json")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
