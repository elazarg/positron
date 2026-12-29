"""Follow the confirmation through an interrupted check in the portable VM."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.portable_boot.guest import guest
from bench.portable_boot.observe import CYAN, DIM, WHITE, wait
from bench.portable_keep.__main__ import CHECKING, REJECTED, VERIFIED, Store, reopen
from bench.portable_keep.build import VERSION
from bench.portable_keep.service import HELLO, Frame
from bench.reflex_lab.guest import require

from . import linux, study

UNKNOWN = "Readback unavailable    /    Result unknown"
CONFLICT = "Conflict    /    Draft in RAM"
CASES = ("keep", "change", "conflict", "ram")
REPLACEMENTS = ("between", "inflight")


class Interruption:
    """These two interventions belong to the experiment, outside the operator."""

    during_check = None
    buffered_second = False

    def pause(self):
        if self.during_check:
            action, self.during_check = self.during_check, None
            action()

    def _read(self, number, span):
        self.pause()
        if self.buffered_second and len(self.reads) == 2:
            sample = linux.revision(
                self.fd, self.filename(number), self.size, span, direct=False
            )
            if sample.data != b"sun" or sample.charge != 0:
                raise AssertionError("Buffered control did not reproduce the ambiguity")
            return sample
        return super()._read(number, span)


class Fixture(Interruption, linux.ReadbackFolder):
    def _probe(self, blocks):
        self.pause()
        return super()._probe(blocks)


class Live(Interruption, study.Recorded):
    interrupt_second = False

    def _read(self, number, span):
        result = super()._read(number, span)
        if self.interrupt_second and len(self.reads) == 2:
            if result.data != b"sun" or result.charge != span:
                raise AssertionError(
                    "Expected a qualifying transfer before worker loss"
                )
            self.fresh.machine.stop()
        return result


def run(image, fresh, accel, case, root, out, *, binary=None):
    require(case in CASES or binary and case in REPLACEMENTS, "Unknown workspace trial")
    generations = []
    with (
        TemporaryDirectory(dir=root) as tmp,
        guest(image, accel, 1024, 768, copy_port=True) as vm,
        closing(
            Fixture(Path(tmp), fresh)
            if binary is None
            else Live(Path(tmp), fresh, binary)
        ) as folder,
        closing(Store(vm.work, folder)) as store,
    ):
        folder.buffered_second = case == "change"
        if binary:
            folder.interrupt_second = case == "inflight"
        observed, frames = [], []
        peer = store.service

        def shown(text, status, screen=None):
            wait(
                vm.capture,
                lambda s: (
                    s.note(text + " ")
                    and s.says(232, 57, "sun ", WHITE)
                    and s.says(16, s.h - 40, status, CYAN)
                    and (text == "sunr" or s.says(s.w - 292, s.h - 40, REJECTED, DIM))
                ),
                f"{text} / {status}",
                6,
            )
            observed.append([text, status])
            if screen and accel == "kvm":
                vm.save(out / f"{screen}.png")

        def exchange(expected, *, drop=False, late=None):
            request = Frame.receive(store.port)
            require(request == expected, "Unexpected frame from the workspace")
            if late:
                store.port.sendall(late.encode())
                store.quiet(0.15)
                shown("sunrise", CHECKING)
            reply = peer.reply(request)
            if request.op == b"R":
                generations.append(fresh.generation)
            if reply.op == b"D":
                require(reply.data == b"sun", "Wrong revision before transmission")
            frames.append(
                [request.op.decode(), request.number, reply.op.decode(), drop]
            )
            if drop:
                store.close()
            else:
                if case == "conflict" and reply.op == b"D":
                    reply = Frame(b"D", peer.binding, number=reply.number, data=b"sin")
                store.port.sendall(reply.encode())
            return reply

        def during_check():
            # Hold the first scratch question, or the first live command
            # in the revision-only trial, across another desktop input.
            vm.press("i")
            shown("sunri", CHECKING, "learning" if case == "keep" else None)

        folder.during_check = during_check
        wait(vm.capture, lambda s: s.home(VERSION), "home", 40)
        require(exchange(HELLO).op == b"O", "Missing offer")
        vm.press("esc", *"sun", "f2", "f3")
        query = Frame(b"Q", peer.binding)
        require(exchange(query).op == b"O", "Missing fresh observation")
        ack = exchange(Frame(b"W", peer.binding, data=b"sun"), drop=True)
        require(ack.op == b"A", "Publication failed")
        vm.press("r")
        shown("sunr", "Write unverified    /    Edits in RAM")
        store.connect()
        vm.press("f4")
        first = exchange(Frame(b"R", peer.binding, number=1), drop=True)
        require(first.op == (b"N" if case == "ram" else b"D"), "First read failed")
        require(folder.during_check is None, "Check did not overlap input")
        first_machine = fresh.machine
        if case == "between":
            first_machine.stop()
            require(not first_machine.running, "Old read worker survived")
        vm.press(*"se")
        shown("sunrise", CHECKING)
        vm.press("f4")
        shown("sunrise", UNKNOWN)
        store.connect()
        vm.press("f5")
        require(exchange(query).op == b"O", "Missing reattachment")
        reply = exchange(Frame(b"R", peer.binding, number=2), late=first)
        if case in ("change", "inflight"):
            require(reply.op == b"N", "Incomplete check unexpectedly qualified")
            shown("sunrise", UNKNOWN, "withdrawn" if case == "change" else None)
            if case == "inflight":
                require(not first_machine.running, "Worker survived the interruption")
                vm.press("s")
                shown("sunrises", UNKNOWN, "offline")
                vm.press("backspace")
                shown("sunrise", UNKNOWN)
            vm.press("f5")
            require(exchange(query).op == b"O", "No recovery offer")
            reply = exchange(Frame(b"R", peer.binding, number=3))
        if case in REPLACEMENTS:
            require(
                first_machine is not fresh.machine
                and fresh.machine.running
                and generations[-1] == generations[0] + 1,
                "Missing replacement read worker",
            )
        final = {"ram": UNKNOWN, "conflict": CONFLICT}.get(case, VERIFIED)
        require(reply.op == (b"N" if case == "ram" else b"D"), "Unexpected reply")
        shown("sunrise", final, case)
        store.quiet(0.25)
        data = reopen(store.path)
        require(
            data == b"sun"
            and folder.puts == [1]
            and list(folder.path.iterdir()) == [store.path],
            "Wrong revision or extra publication",
        )
        vm.no_writes(image)
        return {
            "case": case,
            "accelerator": accel,
            "frames": frames,
            "observed": observed,
            "attempts": folder.attempts,
            "generations": generations,
            "reopened": data.decode(),
            "writes": len(folder.puts),
            "guest_disks": vm.drive_stats(),
        }
