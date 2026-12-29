"""Restrict RV64 proposals to read lengths and forwarding decisions."""

import struct
from contextlib import contextmanager
from hashlib import sha256

from bench.reflex_lab import guest
from bench.reflex_lab.effects import Resident
from bench.reflex_lab.guest import require
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.transcript.replay import validate
from harness.transcript.writer import Transcript
from harness.verbs.api import RigClosed
from harness.verbs.transcribe import TranscribingRig

from . import audit

REGISTERS = struct.Struct("<HHI")
PROGRAM = struct.Struct("<15I")


def expected(unit):
    shift = audit.QUESTIONS.index(unit)
    return PROGRAM.pack(
        0x00055303,
        0xFFF30293,
        (9 + shift) << 20 | 0x2D293,
        0x00128293,
        shift << 20 | 0x29293,
        0x02060063,
        0x00255383,
        0x00734333,
        0x00929293,
        0x00456383,
        0x0072C2B3,
        0x0062E2B3,
        0x0012B293,
        0x02550423,
        0x00100073,
    )


def learn(resident, size, prior, observe):
    require(1 <= size <= 4096 and 0 < prior <= audit.ALL, "Bad read request")
    resident.resume(a0=prior << 16 | size)
    probes = []
    mask = prior
    while resident.state.pc == resident.symbols["_observe"]:
        q, before = resident.state.x[10:12]
        require(
            mask == before
            and mask
            and len(probes) < 4
            and q in audit.QUESTIONS
            and q == audit.question(mask, size),
            "Unexpected calibration request",
        )
        reply = observe(q)
        require(reply in range(4), "Bad calibration result")
        probes.append([mask, q, reply])
        mask = audit.narrow(mask, q, reply)
        resident.resume(a0=reply)
    require(resident.state.pc == resident.symbols["_selected"], "Planner exited")
    address, live, unit = resident.state.x[10:13]
    require(live == mask, "Guest dropped or invented a possibility")
    row = {"size": size, "prior": prior, "probes": probes, "live": live, "unit": unit}
    solutions = audit.actions(mask, size)
    if not mask or solutions == {0}:
        require(not address and not unit, "Refusal exposed code")
        return row, None
    require(
        len(solutions) == 1 and unit == audit.QUESTIONS[max(audit.models(live))],
        "Unjustified proposal",
    )
    code = _checked_code(resident, address, unit)
    row["sha256"] = sha256(code).hexdigest()
    return row, code


def _checked_code(resident, address, unit):
    require(
        guest.STACK <= address <= guest.LAB + guest.CELL - PROGRAM.size,
        "Bad code pointer",
    )
    code = resident.port.peek(address, PROGRAM.size)
    require(code == expected(unit), "Unexpected instructions")
    return code


def attempt(resident, size, prior):
    """One authorized read is also an observation. Independently bound its effects."""
    require(1 <= size <= 4096 and 0 < prior <= audit.ALL and prior & 15, "Bad trial")
    resident.resume(a0=1 << 32 | prior << 16 | size)
    require(resident.state.pc == resident.symbols["_selected"], "Unexpected probe")
    address, live, unit, *groups = resident.state.x[10:16]
    span = min(audit.actions(prior, size) - {0})
    require(
        live == prior and unit in audit.QUESTIONS and audit.rounded(size, unit) == span,
        "Wrong first read",
    )
    require(
        groups == [audit.narrow(prior, span // audit.BLOCK, r) for r in range(3)],
        "Invalid successor beliefs",
    )
    require(
        unit == audit.QUESTIONS[max(audit.models(groups[audit.CHARGED]))],
        "Wrong alignment for survivors",
    )
    return unit, groups, _checked_code(resident, address, unit)


@contextmanager
def installed(port, code, size, unit):
    """The only outputs we act on are a bounded request and a fresh completion."""
    require(code == expected(unit) and 1 <= size <= 4096, "Unsafe read controls")
    stop = guest.CODE + len(code) - 4

    def invoke(phase, count, charge):
        return guest.callback(
            port, phase, REGISTERS.pack(size, count, charge), guest.RAM, stop=stop
        )

    try:
        port.poke(guest.CODE, code)
        require(port.peek(guest.CODE, len(code)) == code, "Readback mismatch")
        span = audit.BLOCK * invoke(0, 0, 0)
        require(span == audit.rounded(size, unit), "Wrong read command")

        def forward(count, charge):
            if not (0 <= count <= span and 0 <= charge < 2**32):
                return False
            decision = invoke(1, count, charge)
            require(decision == int(count == size and charge == span), "Wrong verdict")
            return bool(decision)

        yield span, forward
    finally:
        guest.withdraw(port)


class Workers:
    """Restart only the disposable read VM. No store or request lives in it."""

    def __init__(self, port, checker):
        self.port = port
        self.checker = checker
        self.machine = port.inner.machine
        self.info = self.prepare()
        self.started = False
        self.generation = 1

    def prepare(self):
        _, hz, cells = guest.prepare(self.port)
        return {
            "timebase_hz": hz,
            "pmp": cells,
            "checker": guest.load_checker(self.port, self.checker),
            "gate_sha256": sha256(guest.GATE.read_bytes()).hexdigest(),
        }

    def __call__(self):
        if not self.machine.running:
            self.port.reset()
            require(
                self.prepare() == self.info, "Read worker image or isolation changed"
            )
            self.machine = self.port.inner.machine
            self.generation += 1
            self.started = False
        resident = Resident(self.port, self.checker)
        self.started = True
        return resident

    def retire(self):
        # A timed-out VM may still be running. Release this private QEMU
        # instance even if the interruption happened during preparation.
        self.port.inner.close()

    def measurement(self):
        if self.started and self.machine.running:
            try:
                return guest.stack_depth(self.port)
            except RigClosed:
                # The UI may close after an interrupted read.
                return None
        return None


@contextmanager
def workshop(work):
    """Keep the transcript local. Neither cell gets a host path or file contents."""
    checker = guest.build_checker("readback")
    path = str(work / "gate.jsonl")
    with Transcript(path, meta={"experiment": "workspace-readback"}) as log:
        # Local QEMU only. Bound each gate reply, including withdrawal.
        raw = GatePortRig(GatePortConfig(kernel=str(guest.GATE), timeout=2.0))
        port = TranscribingRig(raw, log)
        try:
            workers = Workers(port, checker)
            info = workers.info.copy()
            yield workers, info
            info["stack_changed_bytes_from_top"] = workers.measurement()
            if workers.generation > 1:
                info["guest_generations"] = workers.generation
        finally:
            port.close()
    require(not validate(path), "Invalid gate transcript")
