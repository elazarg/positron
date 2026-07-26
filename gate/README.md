# gate — the machine-resident stub

*~1425 lines of Rust and assembly. Everything else on this machine, the operator put there.*

The gate is an actuator. It executes verbs arriving on the port and forwards events to the port.
It never chooses among alternatives. If you find a policy in here, that is a bug against
`DESIGN.md` §9, and it is the most interesting kind of bug this project can have.

```
src/
  main.rs      entry, the boot handshake, hello, the actuator loop        112
  port.rs      framing, CRC32, the resynchronising decoder, every event   314
  harts.rs     the hart table, the parking loop, run/park                 220
  route.rs     the route table, mideleg/medeleg, the PLIC                 188
  verbs.rs     dispatch of the eight verbs                                175
  trap.rs      the M-mode vector: save, classify, service or freeze       147
  csr.rs       the curated CSR table for `sysreg`                         118
  clint.rs     the one timer, and the IPI                                  46
  uart.rs      the port's transport, and nothing else                      42
  pmp.rs       locking the gate's own range against S/U                    25
  platform.rs  the four addresses the gate is born knowing                 19
```

`python3 tools/kloc.py` enforces the budget. It is a design constraint (§2), not a style guide, and
going over it is a falsification-#1 data point (§13.1) rather than a reason to raise the number.

## Read this first

`main.rs::actuator` is the whole of the operating system that has to be on the machine:

```rust
loop {
    if uart::has_byte() && port::service(usize::MAX) { /* note we heard from the operator */ }
    harts::drain_reports();
    if c.cmd.load(Acquire) == harts::CMD_RUN { harts::resume_self(); }
}
```

Drain what arrived, in arrival order. Tell the mind about any hart that froze. There is no queue to
prioritise and no notion of importance.

## The anti-requirements checklist (DESIGN.md §9), audited

| # | The gate must never contain | Status | Where that is decided |
|---|---|---|---|
| 1 | **A choice among runnable things** | satisfied | `trap.rs::trap_rust` classifies by cause, which is a lookup, not a preference. `main.rs::actuator` has no queue. The watchdog preempts *to the actuator loop* unconditionally — a comeback, not a schedule. |
| 2 | **A memory policy** | satisfied | No allocator, and none for anyone else. Every buffer is fixed at link time: `[HartCtl; 8]`, `[Entry; 96]`, two `[u8; 4116]` port buffers, eight 4 KiB stacks. `poke` writes where it is told and maps nothing. |
| 3 | **Persistent state or formats** | satisfied | The gate never touches a disk and has no disk driver to touch one with. Stateless across reboot: `hello` is recomputed every time. |
| 4 | **A namespace** | satisfied | Physical names only: addresses, hart ids, and vector numbers that are the ISA's own cause numbers plus a fixed offset (`route.rs`, mirroring `schema.py`). No PIDs, no handles, no ids the gate invented. |
| 5 | **A workload-facing interface** | satisfied | There is no way for S/U-mode code to call the gate. It has no `ecall` handler of its own — an `ecall` from S-mode is an exception like any other, and it freezes the context unless the *operator* routed it somewhere. The gate's only client is the port. |
| 6 | **Drivers** | satisfied | Two: the 16550 the port speaks through, and the CLINT that is its one timer. The PLIC is configured but not driven — `route` writes enable bits and `service_external` claims and completes, which is the minimum for "source *n* fired" and carries no device knowledge. |
| 7 | **Mandatory on-machine components** | satisfied | A gate with zero recipes installed boots, sends `hello`, and answers verbs. That is what `./mx demo m1` step 1 shows. |
| 8 | **Self-modification** | satisfied | Nothing generates or patches code. This is *why* `sysreg` is a curated table — see below. |

Item 9 (no mandatory admission ontology) is a platform property rather than a gate one, and holds:
`run` takes a hart, a pc, some registers and a privilege. No manifest, contract, certificate or
budget is required by anything on the machine.

## Five honest limits

These are real, they were discovered by building it, and none of them is hidden in a commit message.

**1. `sysreg` is a curated table, because §9.8 forbids the alternative.** RISC-V encodes the CSR
number as an *immediate*: there is no `csrr rd, rs`. Generic access to an arbitrary CSR would
require the gate to generate an instruction at run time, which anti-requirement 8 forbids outright.
So `csr.rs` is a `match` over the ~40 CSRs this gate can name, and an unknown one is refused with
`Nak::BAD_ARGS` rather than answered with a silent zero. A mind that needs a CSR outside the table
is asking for a gate rebuild. That is the price of not generating code, and it is worth paying.

**2. The `L` bit is not set on the PMP entries, and "locked" in §4 does not mean what it sounds
like.** `L` means "enforced against M-mode too, and immutable until reset". Setting it on the gate's
own range would deny the gate access to its own code, and the next instruction fetch would fault
forever. What actually protects the gate from S/U-mode is that the entry exists at all: PMP is
checked on every S/U access, and `pmpcfg`/`pmpaddr` are M-mode CSRs no S-mode code can reach. `L`
would only defend against *untrusted M-mode code*, and there is none — see limit 3.

**3. PMP does not constrain DMA.** A DMA-capable device delegated to an untrusted job writes
wherever its descriptors say, gate range included. `DESIGN.md` §7 and §12 both say so. M1 delegates
no DMA device; M6 is where an IOMMU has to answer for it. Nothing in this gate should be read as
protecting against a device.

**4. The gate refuses to place a hart at M-mode.** This is the most consequential decision in the
tree, so it is argued in full in `harts.rs`. In short: the sovereignty invariant's mechanism is the
M-mode timer interrupt, and code running *at* M-mode can clear `mstatus.MIE` and zero `mie`, after
which nothing returns control to the gate. Under the **recoverable constitution** (§11 — the only
one used before M5) `run(priv=M)` and `route(..., M)` answer `Nak::SOVEREIGNTY`.

Nothing is lost: reflexes run at S-mode and reach the metal just as fast, `route` delegates straight
to S-mode, and `sysreg` gives the mind M-mode *register* access without any M-mode *code* existing.
This is not a policy about workloads — it is the constitution, which §11 defines as a build-time
configuration of the gate, and it is the one place the gate is permitted an opinion.

**5. One `stvec`, so one direct entry point.** RISC-V gives a hart exactly one `stvec`. A second
`DIRECT` route to a *different* pc is refused with `Nak::BAD_ARGS`, and the gate does not invent a
dispatch table. Demultiplexing among causes is four instructions — but they are four instructions of
policy about who gets what, in the trusted base, indexed by a name the gate invented. The reflex
reads `scause` and branches. **This refusal is where falsification #1 would begin**, and it is
deliberately visible rather than quietly accommodated.

## What the milestone text asked for, and what is here instead

PLAN.md M1 asks for a "UART echo reflex". This tree ships `recipes/ecall-reflex` instead, and the
substitution is a platform limitation rather than a design one: QEMU `virt` has exactly one 16550,
and the gate's *port* is that UART. A reflex owning its receive FIFO would eat the operator's own
frames. `recipes/README.md` records the alternatives that were considered and measured.

The property the criterion is actually about — an event entering installed code by hardware
delegation, with no gate code executing per event — is measured, and is stronger evidence than an
echo would have been: 3.2–3.5 million events per second, with the gate contributing ~3×10⁻⁶ frames
per event (those being watchdog heartbeats, not involvement). See `bench/results/M1-exit.md`.

## Three things that were wrong, and how they were found

Recorded because a 1.4 kloc trusted base earns trust by saying what went wrong in it.

1. **Nested traps corrupted the gate's own stack.** The trap stub reloaded `sp` from
   `HartCtl.stack` unconditionally. When the boot hart took its own watchdog tick *while executing
   the actuator loop*, that reset `sp` to the top of the stack the loop was already using and
   overwrote its frames. Found by `tests/test_gate_boot.py`, which degraded from a wrong answer to a
   wedged machine over three consecutive tests. The stub now checks `mstatus.MPP` and nests on the
   current stack when the interrupted context was already the gate's.
2. **A pending `run` could be silently eaten.** `trap_rust` ended with
   `cmd.swap(CMD_NONE)`, which destroyed a `CMD_RUN` the actuator loop had not collected yet: the
   operator saw the verb succeed and nothing happened. It now consumes `CMD_PARK` with a
   compare-exchange and leaves anything else alone.
3. **`route` only reached the hart that serviced the frame.** `mideleg`, `medeleg` and `stvec` are
   per-hart CSRs, and `route` is a machine-wide instruction, so a binding made while hart 1 was
   parked never reached hart 1 — the reflex simply never fired. Bindings are now recorded once and
   adopted by each hart in `resume` (immediately, so `route` then `run` works in that order) and on
   its next watchdog tick (so an already-running hart catches up).

## Building and testing

```sh
python3 tools/build.py gate      # -> build/gate/gate.elf, .bin, sidecar
python3 tools/kloc.py            # budget, red/green
python3 -m unittest tests.test_gate_boot   # 29 tests, all against a booted gate
./mx demo m1                     # the M1 exit demonstration
```

There is deliberately **no host-target Rust unit test of the codec**. The evidence that matters is
that the gate's own decoder, compiled for RISC-V and running under QEMU, agrees byte-for-byte with
`harness/protocol/codec.py` — which `tests/test_gate_boot.py::TestGateProtocol` establishes on a real
wire, including resynchronisation past garbage, a truncated frame, and a corrupted CRC. A gate that
passed a host recompilation of its codec and then wedged on the second frame would have passed
nothing.
