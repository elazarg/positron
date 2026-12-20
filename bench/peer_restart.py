"""Kill and restart the Linux folder service during a guest notebook copy."""

import argparse
import asyncio
import json
import multiprocessing
import signal
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bench import note_witness, touch_startup
from bench.operator import note_target
from bench.x86_ble import check
from harness.cockpit.revisions import Phase, RevisionPeer, Step, status
from harness.worlds.native import folders
from harness.worlds.native.linux import Folder

CASES = ("selected", "claimed", "published", "conflict")
PENDING = ("OUTCOME UNKNOWN", "CHECK REVISION")
FINAL = {
    Phase.VERIFIED: ("COPY VERIFIED", "EDITS UNSAVED"),
    Phase.CONFLICT: ("COPY DIFFERS", "CHECK PEER FOLDER"),
    Phase.SENT: PENDING,
}
FRAMES = ["selected", "edited without service", "edited after recovery"]


def passed(row):
    """Check effect order, including absence of a second write attempt."""
    case = row["case"]
    cut = "claimed" if case == "conflict" else case
    first = ["probe", "offer", "probe", "selection"]
    if cut != "selected":
        first.append("claim")
    if cut == "published":
        first.append("put 1")
    after = (
        ["probe", "offer", "probe", "selection", "claim", "put 1"]
        if cut == "selected"
        else ["offer"]
    )
    after.append("read 1")
    if case != "claimed":
        after.append("compare")
    result, files = {
        "selected": ("VERIFIED", 1),
        "claimed": ("SENT", 0),
        "published": ("VERIFIED", 2),
        "conflict": ("CONFLICT", 1),
    }[case]
    return (
        row["cut"] == cut
        and row["first"] == {"result": "SIGKILL", "trace": first}
        and row["substitute"] == {"result": "different folder", "trace": []}
        and row["replacement"] == {"result": result, "trace": after}
        and row["files"] == files
        and row["contents_match"]
        and row["slot"] == 1
        and row["pixels"] == FRAMES
    )


class Channel:
    """The child asks the parent for notebook messages only."""

    def __init__(self, pipe, cut):
        self.pipe = pipe
        self.cut = cut

    def stop(self, point):
        if self.cut == point:
            self.pipe.send(("stop", point))
            self.pipe.recv()
            raise AssertionError("Expected to be interrupted")

    async def request(self, op=0, offset=0, data=b""):
        self.pipe.send(("request", op, offset, data))
        answer = self.pipe.recv()
        if offset == 25:
            self.stop("selected")
        if offset == 19:
            self.stop("claimed")
        return SimpleNamespace(data=answer)


def worker(path, pipe, cut):
    """A fresh interpreter owns the folder and all peer state."""
    channel = Channel(pipe, cut)

    class Observed(Folder):
        def put(self, revision, data):
            pipe.send(("storage", "put", revision))
            super().put(revision, data)
            channel.stop("published")

        def read(self, revision):
            pipe.send(("storage", "read", revision))
            return super().read(revision)

        def probe(self):
            pipe.send(("storage", "probe", 0))
            return super().probe()

    async def copy():
        with (
            patch.object(folders, "Folder", Observed),
            RevisionPeer.for_folder(path, create=bool(cut)) as peer,
        ):
            if cut:
                initial = await peer.attach(channel)
                check(initial.phase == Phase.IDLE, "Notebook already in use")
                pipe.send(("ready",))
                pipe.recv()
                now = await status(channel)
                check(now.step == Step.APPEND, "No guest selection")
            else:
                try:
                    now = await peer.resume(channel)
                except ValueError as exc:
                    if str(exc) != "The folder attachment changed":
                        raise
                    return "different folder"
            if await peer.serve(channel, now) == Step.APPEND:
                await peer.serve(channel, await status(channel))
            return (await status(channel)).phase.name

    pipe.send(("finished", asyncio.run(copy())))


async def service(path, op, *, cut=None, select=None):
    ctx = multiprocessing.get_context("spawn")
    parent, remote = ctx.Pipe()
    child = ctx.Process(target=worker, args=(path, remote, cut))
    child.start()
    remote.close()
    trace = []
    try:
        while True:
            check(await asyncio.to_thread(parent.poll, 15), "Stalled Linux service")
            event, *args = parent.recv()
            if event == "request":
                code, offset, data = args
                check(
                    (code == 0 and offset in (24, 25))
                    or (code == 12 and offset in (18, 19, 20)),
                    "Unexpected message",
                )
                reply = await op.request(code, offset, data)
                if offset != 24:
                    trace.append(
                        {25: "selection", 18: "offer", 19: "claim", 20: "compare"}[
                            offset
                        ]
                    )
                parent.send(reply.data)
            elif event == "ready":
                await select()
                parent.send(True)
            elif event == "storage":
                kind, slot = args
                trace.append(f"{kind} {slot}" if slot else kind)
            elif event == "stop":
                check(cut and args == [cut], "Unexpected cut")
                child.kill()
                child.join(10)
                check(child.exitcode == -signal.SIGKILL, "Service survived cut")
                return {"result": "SIGKILL", "trace": trace}
            else:
                check(event == "finished" and not cut, "Missed the cut")
                child.join(10)
                check(child.exitcode == 0, "Service failed")
                return {"result": args[0], "trace": trace}
    finally:
        if child.is_alive():
            child.kill()
            child.join()
        child.close()
        parent.close()


async def run(tmp, accel, case):
    path = tmp / "folder"
    cut = "claimed" if case == "conflict" else case
    async with touch_startup.dashboard(tmp, accel, preload=True) as (
        radio,
        op,
        capture,
        press,
    ):
        _, build = await note_target.install(op, tmp / "test.pem", physical=False)

        async def select():
            for key in ("2", "n", "s", "u", "n", "tab"):
                press(key)
            await note_witness.observe(
                capture, "sun", 0, "COPY REQUESTED", "AWAIT PEER CLAIM"
            )

        first = await service(path, op, cut=cut, select=select)
        radio.disconnect()
        for key in ("r", "i", "s", "e", "grave_accent"):
            press(key)
        pending = ("COPY REQUESTED", "WAIT FOR PEER") if cut == "selected" else PENDING
        await note_witness.observe(capture, "sunrise", 1, *pending)
        check(radio.advertising, "Peer still connected")
        with closing(Folder(path, create=False)) as independent:
            if case == "published":
                independent.put(2, b"another editor")
            if case == "conflict":
                independent.put(1, b"different")

        fresh = await touch_startup.connect(radio, note_target.RECEIVER)
        await note_target.version(fresh, build["generation"], build["sha256"])
        before = await status(fresh)
        check(before.step == Step.WAIT, "Old offer still active")
        # A new directory at the same pathname, even with a copy of the marker.
        old = path.rename(tmp / "moved")
        path.mkdir()
        (path / folders.MARKER).write_bytes((old / folders.MARKER).read_bytes())
        other = await service(path, fresh)
        check(
            other == {"result": "different folder", "trace": []}
            and await status(fresh) == before,
            "Used the wrong directory",
        )
        (path / folders.MARKER).unlink()
        path.rmdir()
        old.rename(path)
        after = await service(path, fresh)
        result = await status(fresh)
        check(
            result.phase.name == after["result"] and result.revision == 1, "Lost slot"
        )
        press("x")
        await note_witness.observe(capture, "sunrisex", 1, *FINAL[result.phase])
        expected = {
            "selected": [b"sun"],
            "claimed": [],
            "published": [b"sun", b"another editor"],
            "conflict": [b"different"],
        }[case]
        check(
            {p.name: p.read_bytes() for p in path.iterdir() if p.name != folders.MARKER}
            == {Folder.filename(i): b for i, b in enumerate(expected, 1)},
            "Wrong files",
        )
        return {
            "case": case,
            "cut": cut,
            "first": first,
            "substitute": other,
            "replacement": after,
            "slot": result.revision,
            "files": len(expected),
            "contents_match": True,
            "pixels": FRAMES,
            "retries": op.retries + fresh.retries,
            "generation": build["generation"],
            "sha256": build["sha256"],
        }


async def trial(accel):
    runs = []
    for case in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            runs.append(await run(Path(tmp), accel, case))
            check(passed(runs[-1]), f"Unexpected recovery trace for {case}")
    return {"accelerator": accel, "receiver": note_target.RECEIVER, "runs": runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(asyncio.run(trial(args.accel)), indent=2) + "\n"
    if args.output:
        args.output.write_text(report)
    else:
        print(report, end="")


if __name__ == "__main__":
    main()
