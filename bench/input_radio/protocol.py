"""Pull a trace page or ask for one cue on a fresh Input Lab connection."""

import hmac
import struct

from bench.input_lab.wire import CHUNK, FRAME, Frame, check
from harness import x86_ble as ble

READ_FRAME, CONTROL = 0x80, 0x81


class Monitor:
    def __init__(self, link, key):
        self.link = link
        self.key = key
        self.seq = 0

    @classmethod
    async def open(cls, link, root):
        reply = await link.transfer(ble.CHALLENGE)
        check(reply.startswith(ble.CHALLENGE), "Observer challenge unavailable")
        key = ble.challenge_key(root, reply[len(ble.CHALLENGE) :])
        check(key is not None, "Wrong observer key")
        return cls(link, key)

    async def request(self, op, data):
        packet = ble.encode(self.key, self.seq, op, data=data)
        reply = await self.link.transfer(packet)
        check(len(reply) == 5 + FRAME + 16, "Incomplete monitor response")
        body, signature = reply[:-16], reply[-16:]
        check(
            hmac.compare_digest(signature, ble.tag(self.key, b"R" + body)),
            "Bad response tag",
        )
        check(
            struct.unpack_from("<IB", body) == (self.seq + 1, 0),
            "Wrong response sequence",
        )
        Frame.read(body[5:])
        self.seq += 1
        return body[5:]

    async def read(self, trial=None):
        last = trial and trial.latest
        offset = 0
        if last:
            for pos in range(0, last.size, CHUNK):
                if len(trial.pages.get(pos, b"")) < min(CHUNK, last.size - pos):
                    offset = pos
                    break
            else:
                offset = ((last.size - 1) // CHUNK) * CHUNK
        return await self.request(
            READ_FRAME, struct.pack("<II", last.session if last else 0, offset)
        )

    async def command(self, frame, choice):
        return await self.request(CONTROL, frame.command(choice))
