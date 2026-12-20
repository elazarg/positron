"""The puppet — M0's backend, where the gate does not exist yet.

PLAN.md M0: "zero machine-side code — stock QEMU's gdbstub/QMP stands in for the
gate". The point of starting here is that it puts the mind in the loop on day
one and defers every line of machine-side engineering: if an intelligent
operator cannot usefully drive a machine at debugger level, no amount of Rust
will save the idea.

So this class implements the same eight core verbs as the Stage-I gate, over
RSP. Five of them map almost exactly:

    peek  -> m           poke  -> M / X        regs -> g + p
    run   -> P + vCont;c                       park -> 0x03 + g

Three do not, and the honest thing is to say so rather than fake them:

* `route` — QEMU's gdbstub cannot delegate an interrupt vector. Refused.
* `tick`  — there is no machine-side watchdog to adjust. Refused. (An optional
  *host-side* timeout stands in for the sovereignty demonstration and is
  reported as `host-watchdog`, never as `tick`, because it is not the same
  guarantee: it lives on the mind's side of the wire.)
* `sysreg` — works, but only through the register numbers QEMU's target
  description happens to expose, and only for CSRs it names.

`Rig.capabilities` carries that list, the MCP server shows it to the operator,
and every refusal lands in the transcript with `ok=false`. PLAN.md M0 item 4
asks for exactly this: the unsupported verbs "recorded as such".

Two deviations the puppet must invent, both recorded in `Hello.backend` and in
`DEVIATIONS` below:

1. **A park stub.** The real gate parks a hart by owning its trap vector. The
   puppet has nowhere to park a hart *to*, so it pokes eight bytes of
   `wfi; j -4` into a reserved page and points parked harts at it. A hart is
   "parked" when its pc is that stub and QEMU is not resuming it.

2. **A trap catcher.** Without a gate there is no `mtvec` handler, so an
   unrouted trap on real hardware would spin at `mtvec = 0` forever and the mind
   would never hear about it. The puppet sets every hart's `mtvec` to a second
   reserved address and puts a breakpoint there. A trap therefore stops the VM,
   and the puppet synthesises the `trap{hart, cause, tval, epc, regs}` event the
   gate would have sent. This is the M0 stand-in for "any unrouted trap freezes
   the context and wakes the mind with full registers" (DESIGN.md §7).

Both stubs live in the top 4 KiB of RAM, which the puppet declares as its own
range in `hello` exactly as the gate declares its own. A mind that peeks there
finds them, and should.
"""

from __future__ import annotations

import struct
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator, Mapping

from .. import dtb as dtblib
from ..protocol import schema
from ..protocol.codec import Snapshot
from ..protocol.schema import Nak, Priv, SNAPSHOT_CSRS
from ..verbs.api import (
    RigClosed,
    CAP_PARK,
    CAP_PEEK,
    CAP_POKE,
    CAP_REGS,
    CAP_RESET,
    CAP_RUN,
    CAP_SYSREG,
    CAP_TRAP_EVENTS,
    Event,
    Hello,
    Rig,
    RouteTarget,
    VerbError,
    VerbUnsupported,
    reg_sets,
)
from .machine import Machine, MachineConfig
from .rsp import RspError, RspTimeout, StopReply

#: The signal QEMU's gdbstub reports for a stop caused by a bare 0x03.
SIGINT = 2

#: `wfi` then `j -4` — two instructions, eight bytes, the smallest possible
#: place for a hart to be doing nothing in particular.
PARK_STUB = struct.pack("<II", 0x1050_0073, 0xFFDF_F06F)

#: `nop` then `j -4`.  Stepping through this changes nothing but the pc, which
#: is what makes it safe to step a hart whose state the mind still cares about.
WAKE_STUB = struct.pack("<II", 0x0000_0013, 0xFFDF_F06F)

#: Machine software interrupt enable, in `mie`.
MIE_MSIE = 1 << 3
#: Global interrupt enable for M-mode, in `mstatus`.
MSTATUS_MIE = 1 << 3

#: QEMU's reset ROM at 0x1000 ends with a small table; `ld a1, 32(t0)` and
#: `ld t0, 24(t0)` read the device tree pointer and the kernel entry out of it.
#: Reading those two words is how the mind finds the DTB without any firmware
#: cooperating — and it is verified against the FDT magic before being believed.
RESET_ROM = 0x1000
RESET_ROM_ENTRY_OFF = 0x18
RESET_ROM_DTB_OFF = 0x20

FDT_MAGIC = 0xD00D_FEED

#: How much of the top of RAM the puppet keeps for its two stubs.
RESERVED_LEN = 0x1000

DEVIATIONS = (
    "park-stub: parked harts sit in a poked `wfi; j -4`, not in a gate",
    "trap-catcher: mtvec points at a breakpointed address so traps become events",
    "all-stop: any hart stopping stops the VM; the puppet pauses and re-resumes "
    "around every verb so the mind keeps eyes and hands while harts run (§4)",
    "no-route, no-tick: refused, not emulated",
)

#: CSR numbers the mind is likely to name by number rather than by name. QEMU's
#: target description names them all; this table is only for translating a
#: numeric `sysreg` argument into the name the register map uses.
CSR_NAMES: dict[int, str] = {
    0x100: "sstatus", 0x104: "sie", 0x105: "stvec", 0x106: "scounteren",
    0x140: "sscratch", 0x141: "sepc", 0x142: "scause", 0x143: "stval",
    0x144: "sip", 0x180: "satp",
    0x300: "mstatus", 0x301: "misa", 0x302: "medeleg", 0x303: "mideleg",
    0x304: "mie", 0x305: "mtvec", 0x306: "mcounteren",
    0x340: "mscratch", 0x341: "mepc", 0x342: "mcause", 0x343: "mtval",
    0x344: "mip",
    0x3A0: "pmpcfg0", 0x3A1: "pmpcfg1", 0x3A2: "pmpcfg2", 0x3A3: "pmpcfg3",
    0x3B0: "pmpaddr0", 0x3B1: "pmpaddr1", 0x3B2: "pmpaddr2", 0x3B3: "pmpaddr3",
    0xC00: "cycle", 0xC01: "time", 0xC02: "instret",
    0xF11: "mvendorid", 0xF12: "marchid", 0xF13: "mimpid", 0xF14: "mhartid",
}


class HartState:
    PARKED = "parked"
    RUNNING = "running"
    FROZEN = "frozen"


@dataclass
class PuppetConfig:
    machine: MachineConfig = field(default_factory=MachineConfig)
    workdir: str | None = None
    #: Optional host-side comeback. Not a watchdog in the DESIGN.md §3 sense —
    #: it is on the wrong side of the port — but it makes the M0 workshop able
    #: to take a runaway workload back, which is what a workshop is for.
    watchdog_s: float | None = None
    #: Where the two stubs go. `None` means "top of RAM", resolved from the DTB.
    reserved_addr: int | None = None


class PuppetRig(Rig):
    """QEMU's gdbstub, wearing the gate's interface."""

    name = "puppet-qemu-rsp"

    def __init__(self, cfg: PuppetConfig | None = None, machine: Machine | None = None):
        self.cfg = cfg or PuppetConfig()
        self.capabilities = frozenset({
            CAP_PEEK, CAP_POKE, CAP_REGS, CAP_RUN, CAP_PARK, CAP_SYSREG,
            CAP_RESET, CAP_TRAP_EVENTS,
        })
        self._machine = machine
        self._owns_machine = machine is None
        self._scratch: tempfile.TemporaryDirectory[str] | None = None
        self._hello: Hello | None = None
        self._dtb: dtblib.Dtb | None = None
        self._state: dict[int, str] = {}
        self._serial_mark = 0
        self._nharts = 0
        self.reserved_addr = 0
        self.park_stub_addr = 0
        self.trap_catch_addr = 0
        self.wake_stub_addr = 0
        self.clint_addr = 0
        self._run_started: dict[int, float] = {}
        #: Events noticed while pausing for an unrelated verb.  A trap that lands
        #: exactly when the mind happens to peek is still a trap, and dropping it
        #: because the stop reply arrived on somebody else's errand would lose the
        #: only notification the mind gets.
        self._pending: list[Event] = []

    # -- lifecycle ---------------------------------------------------------

    @classmethod
    def launch(cls, cfg: PuppetConfig | None = None) -> "PuppetRig":
        rig = cls(cfg)
        rig.hello()
        return rig

    @property
    def machine(self) -> Machine:
        if self._machine is None:
            workdir = self.cfg.workdir
            if not workdir:
                self._scratch = tempfile.TemporaryDirectory(prefix="positron-puppet-")
                workdir = self._scratch.name
            self._machine = Machine(self.cfg.machine, workdir)
            self._owns_machine = True
            self._machine.start()
        return self._machine

    @property
    def rsp(self):
        return self.machine.rsp

    def close(self) -> None:
        try:
            if self._machine is not None and self._owns_machine:
                self._machine.stop()
        finally:
            self._machine = None
            self._hello = None
            if self._scratch is not None:
                self._scratch.cleanup()
                self._scratch = None

    def __enter__(self) -> "PuppetRig":
        self.hello()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- boot --------------------------------------------------------------

    def hello(self) -> Hello:
        if self._hello is None:
            try:
                self._hello = self._boot()
            except BaseException:
                # launch() and __enter__ both fail before the caller owns us.
                self.close()
                raise
        return self._hello

    def reset(self) -> Hello:
        """The workshop's reset button (PLAN.md M0 item 5)."""
        self.machine.reset()
        self._hello = None
        self._state.clear()
        self._serial_mark = 0
        # Events and timers belong to the machine that was just power-cycled.
        # A trap noticed before the reset and delivered after it would describe
        # a hart that no longer exists in that state.
        self._pending.clear()
        self._run_started.clear()
        return self.hello()

    def _boot(self) -> Hello:
        _ = self.machine  # starts QEMU, paused at the reset vector
        dtb_addr, dtb_blob = self._find_dtb()
        self._dtb = dtblib.Dtb.parse(dtb_blob)

        harts = self._dtb.harts()
        self._nharts = len(harts) or self.cfg.machine.harts
        ranges = self._dtb.memory_ranges()
        if not ranges:
            raise VerbError(Nak.BAD_ARGS, "device tree declares no memory")
        ram_start, ram_len = ranges[0]

        self.reserved_addr = (
            self.cfg.reserved_addr
            if self.cfg.reserved_addr is not None
            else ram_start + ram_len - RESERVED_LEN
        )
        self.park_stub_addr = self.reserved_addr
        self.trap_catch_addr = self.reserved_addr + 0x40
        self.wake_stub_addr = self.reserved_addr + 0x80
        self.clint_addr = self._find_clint()

        self._install_stubs()

        for hart in range(self._nharts):
            self._state[hart] = HartState.PARKED

        self._serial_mark = 0
        return Hello(
            proto_ver=schema.PROTO_VERSION,
            gate_ver=0,  # there is no gate: that is the whole point of M0
            nharts=self._nharts,
            boot_hart=0,
            gate_start=self.reserved_addr,
            gate_len=RESERVED_LEN,
            dtb_addr=dtb_addr,
            dtb_len=len(dtb_blob),
            tick_us=0,  # no machine-side watchdog exists to have a period
            backend=self.name,
        )

    def _find_dtb(self) -> tuple[int, bytes]:
        """Read the device tree out of the machine, the way the mind will have to.

        QEMU's reset ROM holds a pointer to it. If that layout ever changes, fall
        back to asking QEMU for the blob and poking it into the reserved page —
        which is a lie about *where* it is, so it is recorded as a deviation.
        """
        try:
            rom = self.rsp.read_mem(RESET_ROM, 0x30)
            addr = struct.unpack_from("<Q", rom, RESET_ROM_DTB_OFF)[0]
            header = self.rsp.read_mem(addr, 8)
            magic, total = struct.unpack(">II", header)
            if magic == FDT_MAGIC and 64 <= total <= (1 << 20):
                return addr, self.rsp.read_mem(addr, total)
        except RspTimeout:
            raise
        except (RspError, struct.error, IndexError):
            pass

        blob = self.machine.dump_dtb()
        addr = (self.cfg.reserved_addr or 0) or 0x8800_0000
        self.rsp.write_mem(addr, blob)
        return addr, blob

    def _find_clint(self) -> int:
        """Where the machine's interrupt controller is — asked, not assumed.

        `run` needs it: see `_unhalt`.  The address comes from the device tree
        the mind just parsed, which is the only place a mind should ever get an
        address from.
        """
        if self._dtb is None:
            return 0
        for node in self._dtb.root.by_compatible("riscv,clint0"):
            regs = node.prop_reg()
            if regs:
                return regs[0][0]
        return 0

    def _install_stubs(self) -> None:
        self.rsp.write_mem(self.park_stub_addr, PARK_STUB)
        self.rsp.write_mem(self.trap_catch_addr, PARK_STUB)
        self.rsp.write_mem(self.wake_stub_addr, WAKE_STUB)
        for hart in range(self._nharts):
            self.rsp.select_hart(hart)
            self.rsp.write_reg(self.rsp.regnum("pc"), self.park_stub_addr)
            if self.rsp.has_reg("mtvec"):
                self.rsp.write_reg_named("mtvec", self.trap_catch_addr)
            if self.rsp.has_reg("stvec"):
                self.rsp.write_reg_named("stvec", self.trap_catch_addr)
        self.rsp.insert_break(self.trap_catch_addr)

    # -- pausing around a verb ---------------------------------------------

    def _pause(self) -> list[int]:
        """Stop the machine long enough to act, and report who was running.

        QEMU's gdbstub will not accept a memory or register access while any vCPU
        runs, and on this stub *any* stop stops the whole VM. Without this the
        puppet could do nothing at all while a hart executed — no `peek`, no
        `regs` of a different hart, and no starting a second one — which would
        make M0 far more restrictive than DESIGN.md §4 ("the mind has both eyes
        and hands on the live machine at all times") and §8 (four harts, three
        jobs) describe.

        So every verb brackets itself with the discipline `park` already used:
        interrupt, act, put back whoever was running.
        """
        running = [h for h, st in self._state.items() if st == HartState.RUNNING]
        if not running:
            return []
        stop = self._interrupt()
        if stop is not None:
            # It may not have been *our* interrupt: a hart can fault at the same
            # moment. Classify it, and keep whatever it turned out to be.
            self._pending.extend(self._classify_stop(stop, interrupted=True))
        return [h for h in running if self._state.get(h) == HartState.RUNNING]

    def _interrupt(self) -> StopReply | None:
        stop = self.rsp.stop_and_wait(timeout=5.0)
        if stop is None:
            # The interrupt went unanswered. Either the machine stopped without
            # telling us or the client is a reply behind, and in both cases the next
            # verb would fail for a reason that has nothing to do with the verb.
            # `resync` is the documented escape and this is its caller: interrupt
            # again and insist on evidence of a stop before doing anything.
            stop = self.rsp.resync(timeout=2.0)
            if stop is None:
                raise RspTimeout("no stop reply after two interrupts")
        return stop

    def _resume(self, harts: list[int], what: str = "a verb") -> None:
        """Put back the harts a pause stopped, and never leave the books wrong.

        A hart that cannot be resumed is stopped, whatever `_state` said a
        moment ago. Leaving it marked `RUNNING` would have every later verb
        interrupt a machine that is not running and wait for a stop that never
        comes, so it is recorded as parked where it stands (its pc is left
        alone: `regs` shows where it was) and the mind is told with a `stop`
        event that names the reason.
        """
        for hart in harts:
            if self._state.get(hart) != HartState.RUNNING:
                continue
            try:
                self.rsp.cont(self.rsp.thread_of(hart))
            except (RspError, OSError) as exc:
                self._state[hart] = HartState.PARKED
                self._run_started.pop(hart, None)
                self._pending.append(Event("stop", {
                    "hart": hart, "signal": 0,
                    "reason": f"not resumed after {what}: {exc}",
                }))

    @contextmanager
    def _paused(self, what: str) -> Iterator[None]:
        """Pause, let the caller act, resume: with every failure classified.

        `peek` and `poke` already turned a transport failure into `RigClosed`
        and a debugger refusal into `VerbError`. The other verbs let the raw
        `RspError` (or the socket's own `OSError`) through, which the
        transcript records as an anonymous harness exception, and `run` did
        not resume the harts it had paused when it failed.
        """
        try:
            resumed = self._pause()
        except (RspError, OSError) as exc:
            raise self._wrap(exc, what) from exc
        try:
            yield
        except (RspError, OSError) as exc:
            raise self._wrap(exc, what) from exc
        finally:
            self._resume(resumed, what)

    # -- verbs -------------------------------------------------------------

    def peek(self, addr: int, length: int) -> bytes:
        if length < 0:
            raise VerbError(Nak.BAD_ARGS, "negative length")
        with self._paused(f"peek 0x{addr:x}+{length}"):
            return self.rsp.read_mem(addr, length)

    def poke(self, addr: int, data: bytes) -> None:
        # The gate refuses writes into its own range; the puppet's stubs are the
        # closest thing it has to one, and letting the mind overwrite them would
        # silently break park and trap reporting.
        lo, hi = self.reserved_addr, self.reserved_addr + RESERVED_LEN
        if self.reserved_addr and addr < hi and addr + len(data) > lo:
            raise VerbError(
                Nak.GATE_RANGE,
                f"0x{addr:x}+{len(data)} overlaps the puppet's own range "
                f"[0x{lo:x}, 0x{hi:x}) — the park stub and trap catcher live there",
            )
        with self._paused(f"poke 0x{addr:x}+{len(data)}"):
            self.rsp.write_mem(addr, data)

    def regs(self, hart: int) -> Snapshot:
        self._check_hart(hart)
        if self._state.get(hart) == HartState.RUNNING:
            raise VerbError(
                Nak.HART_RUNNING,
                f"hart {hart} is running; park it first (its registers are not a "
                "consistent snapshot while it executes)",
            )
        with self._paused(f"regs hart {hart}"):
            return self._snapshot(hart)

    def run(self, hart: int, pc: int, regs: Mapping[str, int] | None = None,
            priv: Priv = Priv.M) -> None:
        self._check_hart(hart)
        if self._state.get(hart) == HartState.RUNNING:
            raise VerbError(Nak.HART_RUNNING, f"hart {hart} is already running")
        sets = reg_sets(pc, regs)
        what = f"run hart {hart} at 0x{pc:x}"
        with self._paused(what):
            written = 0
            try:
                self._unhalt(hart)
                self.rsp.select_hart(hart)
                for reg_id, value in sets:
                    if reg_id == schema.REG_PC:
                        self.rsp.write_reg(self.rsp.regnum("pc"), value)
                    else:
                        self.rsp.write_reg(reg_id, value)
                    written += 1
                if self.rsp.has_reg("priv"):
                    self.rsp.write_reg_named("priv", int(priv))
                self.rsp.cont(self.rsp.thread_of(hart))
            except (RspError, OSError) as exc:
                # The hart did not start, and saying only that would hide what
                # did happen: some of its entry state may already be written.
                raise self._wrap(
                    exc, f"{what}: the hart did not start and is still parked; "
                         f"{written} of {len(sets)} entry registers had been written"
                ) from exc
            # Only now is it true.
            self._state[hart] = HartState.RUNNING
            self._run_started[hart] = time.monotonic()
        # `_paused` puts back everyone who was already running.

    def park(self, hart: int) -> Snapshot:
        self._check_hart(hart)
        what = f"park hart {hart}"
        if self._state.get(hart) != HartState.RUNNING:
            # Already stopped, but another hart may be running, and the stub
            # answers nothing while one is: pause like any other observation.
            with self._paused(what):
                return self._snapshot(hart)
        others = [h for h, s in self._state.items()
                  if s == HartState.RUNNING and h != hart]
        # Any stop stops the whole VM on this gdbstub, so parking one hart is
        # unavoidably a global pause. The others are put back as they were.
        try:
            stop = self._interrupt()
            if stop is not None:
                # Another hart may have trapped at this very moment; keep that.
                self._pending.extend(self._classify_stop(stop, interrupted=True))
            snap = self._snapshot(hart)
            if self._state.get(hart) == HartState.RUNNING:
                self._freeze(hart, HartState.PARKED)
        except (RspError, OSError) as exc:
            raise self._wrap(exc, what) from exc
        finally:
            self._resume(others, what)
        return snap

    def route(self, vec: int, target: RouteTarget) -> None:
        raise VerbUnsupported(
            "route",
            f"{self.name}: QEMU's gdbstub cannot delegate an interrupt vector. "
            "Vector delegation is exactly what M1's gate exists to provide "
            "(DESIGN.md §4); at M0 the mind is on the path for every event",
        )

    def tick(self, period_us: int) -> int:
        raise VerbUnsupported(
            "tick",
            f"{self.name}: there is no machine-side watchdog at M0. The sovereignty "
            "invariant (DESIGN.md §3) is not demonstrated by this backend; "
            "PuppetConfig.watchdog_s provides a host-side comeback instead, and it "
            "is reported as `host-watchdog`, never as `tick`",
        )

    def sysreg(self, csr: int | str, rw: str = "r", value: int | None = None,
               hart: int = 0) -> int:
        self._check_hart(hart)
        name = CSR_NAMES.get(csr) if isinstance(csr, int) else str(csr)
        if name is None:
            raise VerbError(
                Nak.BAD_ARGS,
                f"csr 0x{csr:x} is not in this backend's name table; pass its name instead",
            )
        if not self.rsp.has_reg(name):
            raise VerbError(
                Nak.BAD_ARGS,
                f"{name!r} is not exposed by this target description "
                f"(QEMU decides which CSRs the gdbstub names)",
            )
        with self._paused(f"sysreg {name} on hart {hart}"):
            self.rsp.select_hart(hart)
            if rw == "w":
                if value is None:
                    raise VerbError(Nak.BAD_ARGS, "sysreg write needs a value")
                self.rsp.write_reg_named(name, value)
                return self.rsp.read_reg_named(name)
            return self.rsp.read_reg_named(name)

    # -- events ------------------------------------------------------------

    def poll_events(self, timeout: float = 0.0) -> list[Event]:
        events: list[Event] = []
        if self._pending:
            events.extend(self._pending)
            self._pending.clear()
        running = [h for h, s in self._state.items() if s == HartState.RUNNING]

        # Device output first: bytes a workload printed before it faulted really
        # did happen before it faulted, and a transcript that reverses them
        # misleads whoever reads it later.
        events.extend(self._drain_serial())

        if running:
            stop = self.rsp.wait_stop(timeout=timeout)
            if stop is not None:
                events.extend(self._handle_stop(stop))
            elif self.cfg.watchdog_s is not None:
                oldest = min(self._run_started.get(h, time.monotonic()) for h in running)
                if time.monotonic() - oldest >= self.cfg.watchdog_s:
                    events.extend(self._host_watchdog(running))
        elif timeout and not events:
            time.sleep(min(timeout, 0.05))
            events.extend(self._drain_serial())
        return events

    def _handle_stop(self, stop: StopReply) -> list[Event]:
        """A stop stops everything; work out what it meant and restore the rest."""
        running = [h for h, s in self._state.items() if s == HartState.RUNNING]
        events = self._classify_stop(stop)
        for other in running:
            if self._state.get(other) == HartState.RUNNING:
                self.rsp.cont(self.rsp.thread_of(other))
        return events

    def _classify_stop(self, stop: StopReply, interrupted: bool = False) -> list[Event]:
        """What did that stop mean?  Freezes the hart if it was a trap.

        `interrupted` says the puppet itself just sent 0x03. The stop reply to
        that interrupt is the puppet's own doing and means nothing about the
        hart it names: QEMU names the hart resumed last, which is a hart the
        mind has running and wants left running. Treating that reply like any
        other stop parked the hart and rewrote its pc to the park stub, so a
        `peek` of something unrelated silently ended the workload. A hart that
        really is sitting on the trap catcher is still a trap, interrupt or not.
        """
        hart = stop.hart if stop.hart is not None else 0
        events: list[Event] = []

        self.rsp.select_hart(hart)
        pc = self.rsp.read_reg(self.rsp.regnum("pc"))

        if interrupted and stop.signal == SIGINT and not stop.exited and (
                pc != self.trap_catch_addr
                or self._state.get(hart) != HartState.RUNNING):
            return events

        if pc == self.trap_catch_addr:
            snap = self._snapshot(hart)
            cause = snap.csrs.get("mcause", 0)
            events.append(Event("trap", {
                "hart": hart,
                "cause": cause,
                "cause_name": _cause_name(cause),
                "tval": snap.csrs.get("mtval", 0),
                "epc": snap.csrs.get("mepc", 0),
                "snapshot": snap,
            }))
            self._freeze(hart, HartState.FROZEN)
        else:
            snap = self._snapshot(hart)
            events.append(Event("stop", {
                "hart": hart, "signal": stop.signal, "pc": pc,
                "reason": stop.reason or "unknown",
                "snapshot": snap,
            }))
            self._freeze(hart, HartState.PARKED)
        return events

    def _host_watchdog(self, running: list[int]) -> list[Event]:
        self.rsp.stop_and_wait(timeout=5.0)
        snaps = {}
        for hart in running:
            snaps[hart] = self._snapshot(hart)
            self._freeze(hart, HartState.PARKED)
        return [Event("host-watchdog", {
            "harts": running,
            "after_s": self.cfg.watchdog_s,
            "note": "host-side comeback, not the DESIGN.md §3 watchdog: it lives on "
                    "the mind's side of the port and guarantees nothing about the machine",
            "pcs": {h: s.pc for h, s in snaps.items()},
        })]

    def _drain_serial(self) -> list[Event]:
        if self._machine is None:
            return []
        text, self._serial_mark = self.machine.serial_since(self._serial_mark)
        if not text:
            return []
        return [Event("uart", {"text": text, "addr": 0x1000_0000})]

    # -- helpers -----------------------------------------------------------

    def _unhalt(self, hart: int) -> None:
        """Make a hart executable again after it has run `wfi`.

        This is the ugliest thing in the puppet and it is worth explaining,
        because it is a *fact about the emulator*, not about POSITRON.

        A RISC-V hart that executes `wfi` stops fetching. In QEMU that is the
        vCPU's `halted` flag, and the flag is not cleared by writing the pc
        through the gdbstub: measured directly — a hart parked in `wfi; j -4`,
        given a new pc and resumed, executes nothing at all. Only a pending
        interrupt clears it, and only while that interrupt stays asserted
        across the resume.

        So `run` un-halts the way real hardware would: it raises the hart's
        machine software interrupt in the CLINT, steps it once, and drops the
        interrupt again. `mstatus.MIE` is cleared for the duration so the hart
        *wakes* without *trapping*, `mie.MSIE` is set because QEMU's
        "does this cpu have work" test consults `mip & mie`, and the single
        step lands on a poked `nop` so the operation cannot perturb any state
        the mind still cares about. Both CSRs are put back afterwards.

        DESIGN.md §4 already says of the real gate: "Parked harts sit in `wfi`;
        `run`/`park` are IPIs." The puppet is obliged to do the same thing by
        hand, which is a small piece of evidence that the verb set describes the
        machine rather than the emulator.
        """
        if not self.clint_addr:
            return
        rsp = self.rsp
        rsp.select_hart(hart)
        saved_mie = rsp.read_reg_named("mie") if rsp.has_reg("mie") else None
        saved_mstatus = rsp.read_reg_named("mstatus") if rsp.has_reg("mstatus") else None
        try:
            if saved_mstatus is not None:
                rsp.write_reg_named("mstatus", saved_mstatus & ~MSTATUS_MIE)
            if saved_mie is not None:
                rsp.write_reg_named("mie", MIE_MSIE)
            rsp.write_reg(rsp.regnum("pc"), self.wake_stub_addr)
            rsp.write_mem(self.clint_addr + 4 * hart, b"\x01\x00\x00\x00")
            rsp.step(rsp.thread_of(hart))
            rsp.wait_stop(timeout=5.0)
        finally:
            rsp.write_mem(self.clint_addr + 4 * hart, b"\x00\x00\x00\x00")
            rsp.select_hart(hart)
            if saved_mie is not None:
                rsp.write_reg_named("mie", saved_mie)
            if saved_mstatus is not None:
                rsp.write_reg_named("mstatus", saved_mstatus)

    def _wrap(self, exc: Exception, what: str) -> Exception:
        """Turn a transport failure into the right *kind* of error.

        A dead QEMU must not arrive as `Nak.BAD_ARGS` — a *mechanical refusal*,
        which the transcript would record as something the machine said and replay
        would demand a fresh machine reproduce. "The socket closed" and "the gate
        said no" are different facts with different fixes, and only one of them is
        something the machine did.
        """
        text = str(exc).lower()
        if isinstance(exc, (EOFError, OSError)) or "closed" in text or "broken" in text \
                or "refused" in text or "reset by peer" in text or "not connected" in text:
            return RigClosed(f"{what}: the machine went away ({exc})")
        if isinstance(exc, RspTimeout):
            # Silence is not a refusal either: nothing on the machine said no.
            return RigClosed(f"{what}: the machine did not answer ({exc})")
        return VerbError(Nak.BAD_ARGS, f"{what}: {exc}")

    def _check_hart(self, hart: int) -> None:
        if not isinstance(hart, int) or hart < 0 or hart >= max(self._nharts, 1):
            raise VerbError(Nak.BAD_HART, f"hart {hart} does not exist "
                                          f"(this machine has {self._nharts})")

    def _freeze(self, hart: int, state: str) -> None:
        """Stop a hart from resuming when the VM next runs."""
        self.rsp.select_hart(hart)
        if state == HartState.PARKED:
            self.rsp.write_reg(self.rsp.regnum("pc"), self.park_stub_addr)
        self._state[hart] = state
        self._run_started.pop(hart, None)

    def _snapshot(self, hart: int) -> Snapshot:
        self.rsp.select_hart(hart)
        core = self.rsp.read_all()
        if len(core) < 32:
            raise RspError(f"incomplete core registers ({len(core)} of 32)")
        x = tuple(core[:32])
        pc = core[32] if len(core) > 32 else self.rsp.read_reg(self.rsp.regnum("pc"))
        priv = self.rsp.read_reg_named("priv") if self.rsp.has_reg("priv") else int(Priv.M)
        csrs = {name: self.rsp.read_reg_named(name) for name in SNAPSHOT_CSRS
                if self.rsp.has_reg(name)}
        return Snapshot(x=x, pc=pc, priv=priv & 3, csrs=csrs)

    # -- what the operator should know about this backend ------------------

    def describe(self) -> str:
        lines = [f"backend {self.name}",
                 f"  capabilities : {', '.join(sorted(self.capabilities))}",
                 "  refused      : route, tick",
                 f"  reserved     : 0x{self.reserved_addr:x} + 0x{RESERVED_LEN:x} "
                 f"(park stub 0x{self.park_stub_addr:x}, trap catcher 0x{self.trap_catch_addr:x})"]
        lines += [f"  deviation    : {d}" for d in DEVIATIONS]
        return "\n".join(lines)

    @property
    def dtb(self) -> dtblib.Dtb | None:
        """The parsed device tree, for callers that want it without re-peeking."""
        return self._dtb


def _cause_name(cause: int) -> str:
    interrupt = bool(cause >> 63)
    code = cause & ((1 << 63) - 1)
    if interrupt:
        return schema.IRQ_NAMES.get(code, f"interrupt:{code}")
    return schema.EXC_NAMES.get(code, f"exception:{code}")
