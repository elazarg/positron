# M1 — Gate. Exit report.

PLAN.md §2 M1 exit criterion:

> boot→`hello`; echo reflex works with zero gate involvement per interrupt; hostile reflex recovered
> without QEMU reset; transcripts replay.

**Met**, with one documented substitution (the reflex's device — see below). Reproduce with
`./mx demo m1`; regression net is `python3 -m unittest tests.test_gate_boot` (29 tests).

- environment: QEMU 10.1.0 `-M virt` RISC-V64, 4 harts, 1 GiB, `-bios none`
- machine-side code: **1425 lines** of Rust + assembly, budget 2000 (`./mx kloc`)
- artifacts: `m1-exit/transcript.jsonl`, `m1-exit/port.bin` (every byte in both directions),
  `m1-exit/verdict.json`, `notes/m1-gate/ledger.json`
- suite: 325 tests, green

## What the gate is

| | |
|---|---|
| `port.rs` | framing, CRC32, resynchronising decoder, every event | 314 |
| `harts.rs` | hart table, parking loop, run/park | 220 |
| `route.rs` | route table, `mideleg`/`medeleg`, PLIC | 188 |
| `verbs.rs` | dispatch of the eight verbs | 175 |
| `trap.rs` | the M-mode vector | 147 |
| `csr.rs` | curated CSR table for `sysreg` | 118 |
| `main.rs` | boot handshake, `hello`, actuator loop | 112 |
| `clint.rs` `uart.rs` `pmp.rs` `platform.rs` | the one timer, the port's transport, PMP, four addresses | 132 |

`gate/README.md` carries the §9 anti-requirements audit item by item, plus five honest limits.

## The headline measurement: a reflex on the metal

`route(16+9, DIRECT(reflex, S))` sets one bit in `medeleg` and writes `stvec`. After that:

| | |
|---|---|
| events serviced by the reflex | **3,495,515** in 1.04 s |
| rate | **3.36 M/s** |
| traps to the gate | **0** |
| gate frames in the window | 13 (watchdog heartbeats) |
| **gate frames per event** | **3.7 × 10⁻⁶** |

That is DESIGN.md §4's claim — "delegated interrupts enter reflexes **directly at hardware speed,
with the gate not on the path**" — measured rather than asserted. The 13 frames are the heartbeat
ticking at its 100 ms period regardless of what is executing; they are not per-event involvement, and
the rate is what proves it: a gate forwarding 3.4 million events per second over a 16550 is not a
thing that can happen.

## Sovereignty — the thing M0 could not demonstrate at all

M0's puppet had to refuse `route` and `tick`: QEMU's gdbstub has no vector delegation and no
machine-side watchdog, so the M0 report had to record the sovereignty invariant as *not
demonstrated*. Here it is mechanical.

A reflex was poked that does everything S-mode can do to lock the machine out —
`csrwi sie, 0`, `csrci sstatus, 2`, then an unbreakable loop — and run at S-mode on hart 1:

- `sie` read back as `0x0`: it really did disable what it could reach.
- The gate ticked **16 times** while it spun: the port never went away.
- `park(1)` returned the hart, with its register file intact.
- The hart ran again afterwards. **No QEMU reset was used** — a reset would have proved nothing.

The mechanism is one hardware fact: `mie` and `mtimecmp` are M-mode CSRs, and an interrupt is taken
whenever the current privilege is below M. S-mode cannot reach either. Which is exactly why the gate
**refuses to place any hart at M-mode** (`Nak::SOVEREIGNTY`): M-mode code *could* clear `mstatus.MIE`
and zero `mie`, and then the guarantee would be false. Under the recoverable constitution (§11) that
refusal is the constitution, not a policy about workloads.

Every attack the demonstration makes is refused:

| attempt | answer |
|---|---|
| `poke` into the gate's own range | `GATE_RANGE` |
| `poke` straddling the gate's last byte | `GATE_RANGE` (and one byte past the end is allowed) |
| `run` a hart at M-mode | `SOVEREIGNTY` |
| `route` the machine timer away — direct *or* to the port | `SOVEREIGNTY` |
| `tick(500)` / `tick(20 s)` | clamped to 1 ms / 10 s, and the reply says what was installed |
| `peek` the gate's own range | **allowed** — a mind that cannot read its TCB cannot audit it |

## A fault is a conversation, on the real gate

`ld x1, 0(x0)` at S-mode: `load-access-fault`, `tval=0x0`, `epc=0x80100080`. The gate froze the
context and emitted the event; `regs(1)` afterwards still returns `pc=0x80100080`. Frozen, not dead —
DESIGN.md §7, with a machine attached rather than a harness breakpoint standing in for one.

## The substitution, stated plainly

The milestone text says "UART echo reflex". This tree ships `recipes/ecall-reflex` instead.

QEMU `virt` has exactly one 16550 and **the gate's port is that UART**. A reflex bound to UART0's
interrupt would drain the receive FIFO the gate polls for the operator's own frames: the operator
would install the reflex and immediately lose the ability to say anything else, including "stop".

`recipes/README.md` records the four options considered. Binding an *exception* instead of a device
interrupt was chosen because it isolates the property under test — no device in the way — and because
an echo's rate is bounded by the serial line, so "the gate is not on the path" would have been
inferred rather than observed. The two proper fixes are named there: a `rtc-tick` recipe on the
goldfish RTC (PLIC 11), or moving the port to a PCI serial device the *mind* enumerates through ECAM
in its own head. The second is better and belongs with M2's virtio work, which needs the same PCI
machinery.

**So: the property M1 asked about is demonstrated and measured. The specific device in the milestone
text is not, for a platform reason, and the fix is scheduled rather than forgotten.**

## Replay

24 commands re-executed against a freshly booted gate, no divergence, 8 observation mismatches
tolerated. Those eight are `park` snapshots and `sysreg` reads of live counters — results the protocol
marks as observations (`schema.RESULT_IS_OBSERVATION`). The reasoning is in `M0-exit.md` and it has
not changed: parking a hart is a mutation and is always re-executed, but the register file it hands
back is wherever that hart happened to be when the interrupt landed, and the moment the operator
chose to park is on the mind's clock.

## Three bugs, and how they were found

A 1.4 kloc trusted base earns trust by saying what went wrong in it. All three were found by
`tests/test_gate_boot.py`, none by reading the code.

1. **Nested traps corrupted the gate's own stack.** The trap stub reloaded `sp` from
   `HartCtl.stack` unconditionally, so when the boot hart took its own watchdog tick *while executing
   the actuator loop*, `sp` was reset to the top of the stack that loop was already using and its
   frames were overwritten. The symptom was three consecutive tests degrading from a wrong answer to
   a wedged machine — which reads like a hart-management bug and is not. The stub now checks
   `mstatus.MPP` and nests on the current stack when the interrupted context was already the gate's.
2. **A pending `run` could be silently eaten.** `trap_rust` ended with a blanket
   `cmd.swap(CMD_NONE)`, which destroyed a `CMD_RUN` the actuator loop had not collected yet: the
   operator saw the verb succeed and nothing happened. It now consumes `CMD_PARK` with a
   compare-exchange and leaves anything else alone.
3. **`route` only reached the hart that serviced the frame.** `mideleg`, `medeleg` and `stvec` are
   per-hart CSRs while `route` is machine-wide, so a binding made while hart 1 was parked never
   reached hart 1 and the reflex simply never fired. Bindings are recorded once and adopted by each
   hart in `resume` and on its next watchdog tick. This is the kind of hidden state §10.3 says must
   not exist, found early.

A fourth defect was in the *test*, and is worth recording for the same reason: a bare `j -4` jumps
four bytes back into whatever is there, not to itself. On a freshly poked page that is zeros, so the
hart took an illegal-instruction fault and the gate correctly froze it — which looked exactly like a
`regs`-of-a-running-hart bug. The gate was right and the test was wrong.

## Anti-requirements, and where falsification #1 would begin

All eight §9 items for the gate are satisfied; `gate/README.md` audits them individually with the
file that decides each. The interesting entry is not a violation but a *refusal*:

RISC-V gives a hart one `stvec`, so a second `DIRECT` route to a different entry point is refused
with `Nak::BAD_ARGS`. A demultiplexer that reads `scause` and branches would be four instructions —
and would be four instructions of policy about who gets what, in the trusted base, indexed by a name
the gate invented (§9.4). Demultiplexing is a reflex's job. **If a future milestone adds that table to
the gate, that is falsification #1 starting**, and it should be logged as such rather than accepted
as convenience.

The gate grew 19 lines during this milestone's bug-fixing (1406 → 1425), all of it mechanism: the
`mstatus.MPP` check, the delegation-sync bookkeeping, and the actuator-loop bitmask. Recorded because
PLAN.md §3 W2 says any growth outside M1 and M5 is a falsification-#1 data point, and the way to keep
that honest is to count it every time.

## Open at M1

- **The reflex device** (above). `rtc-tick` or PCI serial.
- **The gate spins when idle.** The actuator loop polls the UART rather than sleeping, because the
  gate never enables the 16550's interrupt for itself — which is what keeps UART0's PLIC source
  available to `route`. The cost is one hart at 100% host CPU on an idle machine. The alternative
  is that the operator waits up to a watchdog period for every verb. Fixable with a UART interrupt
  routed to the gate at the price of that source; not fixed, and stated.
- **The unreachable-operator backstop demands a keepalive.** §3 promises that "if the operator is
  unreachable for N ticks, all harts park". The gate cannot distinguish an operator that is gone from
  one that is thinking, so `GatePortRig` sends a no-op `tick` every 2 s. This is the only obligation
  the gate places on the mind, and it should be in the design's §3 rather than only in the code.
- **`sysreg` reaches only the boot hart.** Cross-hart CSR access needs the target hart to execute,
  which means parking and IPIs. Refused rather than faked.
- **No measurement of steady-state overhead against a baseline.** That is M2, and it needs the Linux
  comparison rig.
