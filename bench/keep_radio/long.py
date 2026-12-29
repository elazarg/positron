"""Disconnect the USB fixture between the two write pages of a 96-byte note."""

from bench.input_lab.wire import check
from bench.portable_boot.observe import CYAN, wait
from bench.portable_keep.__main__ import VERIFIED, reopen
from bench.portable_keep.service import HEADER
from bench.readback import score
from bench.x86_ble import Peer

from .protocol import COMMAND, PAGE, REVISION, Connection, Service

NOTE = "sunrisemoonlight" * 6
PENDING = "Transfer pending    /    Edits in RAM"


class BetweenPages(Peer):
    write = None

    async def transfer(self, packet):
        if self.write and packet[4] == REVISION:
            turn, offset, _ = COMMAND.unpack_from(packet, 7)
            if turn == self.write and offset == PAGE and self.connections == 1:
                self.radio.disconnect()
                raise ConnectionAbortedError("Interrupted before the second page")
        return await super().transfer(packet)


async def run(vm, radio, key, image, folder, output):
    peer = BetweenPages(radio)
    service = Service(folder)

    def visible(status, edits):
        def matches(s):
            x, step = (s.w - 576) // 2, (s.h - 165) // 12
            return (
                s.note(NOTE[:48])
                and s.says(x, 100 + step, NOTE[48:], size=2)
                and s.says(x, 100 + step * 2, edits + " ", size=2)
                and s.says(16, s.h - 40, status, CYAN)
            )

        wait(vm.capture, matches, status, 10)

    vm.press(*NOTE, "f6")
    peer.connect()
    link = await Connection.open(peer, key, image)
    await link.serve(service)
    wait(
        vm.capture,
        lambda s: s.says(16, s.h - 21, "F2  Select ThinkPad folder"),
        "offer",
    )
    vm.press("f2", "f3")
    row = await link.serve(service)
    check(row.length == len(NOTE) + HEADER.size, "Wrong pending size")
    peer.write = row.turn
    try:
        await link.request(row, service)
    except ConnectionAbortedError:
        pass
    else:
        raise AssertionError("Missed interruption")
    check(
        service.pending and len(service.pending[-1]) == PAGE and not service.attempted,
        "Wrong prefix",
    )
    vm.press(*"rise", "f4")
    visible(PENDING, "rise")
    if output:
        vm.save(output / "partial.png")
    peer.connect()
    link = await Connection.open(peer, key, image)
    resumed = await link.poll()
    check(
        (resumed.turn, resumed.length, resumed.prefix) == (row.turn, row.length, PAGE),
        "Lost cursor",
    )
    request = await link.request(resumed, service)
    check(
        request and request.data == NOTE.encode() and not service.pending,
        "Changed snapshot",
    )
    reading = await link.answer(resumed, service.reply(request), service)
    check(reading.state == "reading", "Missing readback")
    final = await link.serve(service)
    check(final.state == "verified" and not final.length, "Missing verification")
    visible(VERIFIED, "rise")
    path = folder.path / folder.filename(1)
    check(
        folder.puts == folder.reads == [1]
        and list(folder.path.iterdir()) == [path]
        and reopen(path) == NOTE.encode(),
        "Independent long reopen failed",
    )
    score.replay_live(folder.attempts, len(NOTE))
    return {
        "case": "prefix",
        "connections": peer.connections,
        "att_writes": peer.writes,
        "size": len(NOTE),
        "resume_at": resumed.prefix,
        "frame_bytes": resumed.length,
        "publications": folder.puts,
        "reads": folder.reads,
        "attempts": folder.attempts,
        "reopened_bytes": len(NOTE),
        "draft_append": "rise",
        "final": final.state,
    }
