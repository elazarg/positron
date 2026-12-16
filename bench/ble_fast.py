"""Count ATT exchanges for identical terminal workloads. QEMU has no RF timing."""

import argparse
import asyncio
import json
from hashlib import sha256

from bench.ble_live import KEYS, displayed
from bench.ble_usb import boot
from bench.x86_ble import Peer, check, panel
from harness import x86_ble as ble
from harness.live.bridge import Bridge
from tools import build_x86, x86_media


class Link(ble.Bluetooth):
    """Use the operator's fragment sender with a simulated GATT client."""

    def __init__(self, peer, fast):
        super().__init__(None)
        self.peer = peer
        self.client = self
        self.can_stream = fast
        self.ack = self.commands = self.reads = 0

    async def reconnect(self):
        await self.peer.reconnect()

    async def transfer(self, packet):
        return await self._exchange(packet)

    async def write_gatt_char(self, uuid, part, *, response):
        check(uuid == ble.CHARACTERISTIC, "Unknown write")
        if response:
            self.ack += 1
            check(self.peer.radio.att(b"\x12\x09\0" + part) == b"\x13", "Write rejected")
        else:
            check(not part[0] & 128, "Unacknowledged final fragment")
            self.commands += 1
            self.peer.radio.att(b"\x52\x09\0" + part, reply=False)

    async def read_gatt_char(self, uuid, *, use_cached):
        check(uuid == ble.CHARACTERISTIC and not use_cached, "Expected an uncached read")
        data = self.peer.read()
        self.reads += self.peer.reads
        return data

    def counts(self):
        result = dict(write_requests=self.ack, write_commands=self.commands,
                      reads=self.reads, round_trips=self.ack + self.reads)
        self.ack = self.commands = self.reads = 0
        return result


async def exercise(radio, capture, press, fast):
    peer = Peer(radio)
    peer.connect()
    check(not radio.interval_requests, "Requested faster timing before authentication")
    link = Link(peer, fast)
    op = ble.Operator(link, bytes.fromhex(panel(capture())[0](0, 134, 32)))
    bridge = Bridge(op)
    await bridge.install(wide=True)
    check(op.fast == fast and link.stream == fast, "Wrong negotiated mode")
    install = link.counts()
    check(await bridge.step() == "ready", "Missing prompt")
    poll = link.counts()
    before = op.state.next
    for text, status, answer in (("6*7", "answered", "T 42"), ("7*8", "ready", "P 56")):
        for char in text + "\n":
            press(*KEYS.get(char, (char,)))
        if status == "ready":
            displayed(capture, answer, True)  # The second result precedes any poll.
        check(await bridge.step() == status, "Unexpected dispatch")
        if status == "answered":
            displayed(capture, answer, True)
            command = link.counts()
            after = op.state.next
    check(op.state.next == after and after - before == (2 if fast else 3), "Wrong receipts")
    check(bridge.local_meter == 1 and not op.retries, "Unexpected operator activity")
    check(radio.interval_requests == peer.connections == 2, "Interval request count")
    return dict(program_sha256=bridge.term.digest.hex(), program_bytes=len(bridge.term.code),
                assets_bytes=len(bridge.term.assets), install=install, poll=poll,
                first_command_including_poll=command, first_command_receipts=after - before,
                local_result_before_poll=True, declined_interval_requests=radio.interval_requests)


def simulate(accel):
    image = build_x86.verified_image(ble=True)
    report = dict(physical=False, accel=accel,
                  efi_sha256=sha256(x86_media._read_loader(image)).hexdigest())
    for mode in ("legacy", "fast"):
        with boot(accel, image) as (radio, capture, press):
            report[mode] = asyncio.run(exercise(radio, capture, press, mode == "fast"))
    old, new = report["legacy"], report["fast"]
    check(old["program_sha256"] == new["program_sha256"], "Different programs")
    for task in ("install", "poll", "first_command_including_poll"):
        check(new[task]["round_trips"] < old[task]["round_trips"], "No reduction in " + task)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    print(json.dumps(simulate(parser.parse_args().accel), indent=2))
