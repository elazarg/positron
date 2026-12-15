"""Small, repeatable probes for the operator contract. No live machine required.

Print observed outcomes so that later versions can be compared without making
the current failure modes requirements. All writes target temporary fixtures.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from harness.transcript.replay import replay, validate
from harness.transcript.writer import Transcript, read_transcript
from harness.verbs.api import Event
from harness.worlds.mind import MindPort, MindRefused
from tests.test_transcript import FakeRig


def record_cases(folder):
    # The two commands affect independent locations. No later peek would
    # incidentally catch a lost first write.
    file = folder / "commands.jsonl"
    path = str(file)
    with Transcript(path) as log:
        log.cmd("poke", {"addr": 10, "data": b"a"})
        log.cmd("poke", {"addr": 20, "data": b"b"})
    header, one, two = file.read_bytes().splitlines(keepends=True)
    for label, middle in (("intact", one), ("missing", b""), ("unreadable", b"{\n")):
        file.write_bytes(header + middle + two)
        machine = FakeRig()
        result = replay(path, machine, strict=True)
        yield label, dict(validation_issues=len(validate(path)), replay_ok=result.ok,
                          commands=result.compared, first_byte=machine.peek(10, 1).hex())

    path = str(folder / "events.jsonl")
    with Transcript(path) as log:
        log.event("trap", {"hart": 1, "cause": 2})
    machine = FakeRig()
    machine.events.append(Event("trap", {"hart": 2, "cause": 3}))
    yield "different_trap", dict(replay_ok=replay(path, machine, strict=True).ok)

    # A completely written final note can be larger than a tail scan.
    path = str(folder / "resume.jsonl")
    with Transcript(path) as log:
        log.note("x" * 65536)
    with Transcript(path):
        pass
    yield "reopen", dict(sequences=[r.seq for r in read_transcript(path)],
                         validation_issues=len(validate(path)))


def delayed_service():
    machine = FakeRig()
    world = SimpleNamespace(rig=machine, component_plan={
        "example": {"config_addr": 10, "config": "01"}})
    channel = MindPort(world, None, {})
    # Hold the display loop until submit returns. No dispatch is in flight.
    try:
        channel.submit("configure example", timeout=.005)
        caller = "success"
    except MindRefused:
        caller = "MindRefused"
    before = machine.peek(10, 1)
    count = channel.service()
    after = machine.peek(10, 1)
    return dict(caller=caller, serviced_later=count, before=before.hex(), after=after.hex())


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        print(json.dumps(dict(record_cases(Path(directory)), delayed=delayed_service()), indent=2))
