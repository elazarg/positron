"""QEMU rehearsal for a single Freehand task. No agent, provider or physical link."""

import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile

from bench.ble_live import KEYS, displayed
from bench.ble_usb import boot
from bench.operator.local_agent import Journal
from bench.x86_ble import Peer, check, panel
from harness.live.bridge import Bridge
from harness.live.shell import Reply
from harness.x86_ble import Operator

# The fixture asks for an integer so the only model output admitted to the
# unencrypted display is a short decimal answer. Keep commands and deltas out.
TASK = "ask 1 sum squares 1 to 6 as an integer"
START = '{"type":"session","schema":1,"id":"demo","path":"scratch/demo","resumed":false}'
END = '{"type":"result","session":"scratch/demo","status":"done","summary":"91"}'


def project(lines, exit_code):
    """Accept a complete new session and a final result from the same run."""
    stream = iter(lines)
    first = json.loads(next(stream, "null"))
    if (not isinstance(first, dict) or first.get("type") != "session"
            or type(first.get("schema")) is not int or first["schema"] != 1
            or first.get("resumed") is not False
            or not isinstance(first.get("path"), str) or not first["path"]):
        raise ValueError("Expected a fresh schema 1 session")
    final = None
    for line in stream:
        event = json.loads(line)
        if not isinstance(event, dict) or final is not None or event.get("type") == "session":
            raise ValueError("Unexpected event order")
        if event.get("type") == "result":
            final = event
    if (exit_code != 0 or not final or final.get("session") != first["path"]
            or final.get("status") != "done" or not isinstance(final.get("summary"), str)
            or not re.fullmatch(r"[0-9]{1,9}", final["summary"])):
        raise ValueError("No matching numeric result")
    return final["summary"]


class Trial:
    """One task ID in one journal. An unresolved start cannot launch again."""

    def __init__(self, path, local, *, resume=False):
        self.local = local
        self.log = Journal(path, mode="resume" if resume else "create")
        rows = self.log.records
        if resume and [r["kind"] for r in rows] not in (["start"], ["start", "result"]):
            raise ValueError("Unexpected task history")
        self.active = False
        self.starts = 0

    def answer(self, line):
        if line != "ask 1" and not line.startswith("ask 1 "):
            return self.local.answer(line)
        rows = self.log.records
        if line != "ask 1":
            digest = sha256(line.encode("ascii")).hexdigest()
            if rows and rows[0]["digest"] != digest:
                return Reply("1 CONFLICT")
            if not rows:
                self.log.append("start", digest=digest)
                self.starts += 1
                self.active = True
        if not rows:
            return Reply("1 MISSING")
        if rows[-1]["kind"] == "result":
            return Reply("1 DONE " + rows[-1]["number"])
        return Reply("1 WORKING" if self.active else "1 UNKNOWN")

    def finish(self, lines, exit_code):
        if not self.active:
            raise ValueError("No running task")
        self.active = False
        self.log.append("result", number=project(lines, exit_code))


async def exercise(peer, key, capture, press, path):
    bridge = Bridge(Operator(peer, key))
    await bridge.install(wide=True)
    local = bridge.workspace
    trial = bridge.workspace = Trial(path, local)
    frames = []

    def submit(text):
        for char in text + "\n":
            press(*KEYS.get(char, (char,)))

    def observe(text):
        displayed(capture, text, True)
        frames.append(text)

    submit("sq(x)=x*x")
    check(await bridge.step() == "answered", "Missing local rule")
    submit(TASK)
    check(await bridge.step() == "answered", "Missing task receipt")
    observe("T 1 WORKING")
    peer.radio.disconnect()
    before = bridge.op.state.next
    submit("sq 8")
    observe("P 64")
    trial.finish([START, '{"type":"model_call","turn":1}', '{"type":"text","delta":"9"}',
                  '{"type":"retry","attempt":1}', '{"type":"text","delta":"91"}', END], 0)
    submit("ask 1")
    check(peer.radio.advertising, "Unexpected link during local work")
    peer.connect()
    check(await bridge.step() == "answered", "Missing result after reconnect")
    observe("T 1 DONE 91")
    # Reopen only the task journal. The same BLE controller stays alive.
    successor = bridge.workspace = Trial(path, local, resume=True)
    submit(TASK)
    check(await bridge.step() == "answered", "Missing cached result")
    observe("T 1 DONE 91")
    submit("ask 1 change task")
    check(await bridge.step() == "answered", "Missing task conflict")
    observe("T 1 CONFLICT")
    starts = trial.starts + successor.starts
    check(starts == 1, "Duplicate task")
    return dict(physical=False, freehand_invoked=False, synthetic_starts=starts,
                terminal_sha256=bridge.term.digest.hex(), framebuffer=frames,
                receipts_after_reconnect=bridge.op.state.next - before)


def simulate(accel):
    with tempfile.TemporaryDirectory() as root, boot(accel) as (radio, capture, press):
        peer = Peer(radio)
        peer.connect()
        key = bytes.fromhex(panel(capture())[0](0, 134, 32))
        return dict(accel=accel, **asyncio.run(exercise(
            peer, key, capture, press, Path(root) / "task.jsonl")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    print(json.dumps(simulate(parser.parse_args().accel), indent=2))
