# gate — the machine-resident stub

The [x86-64 EFI probe](x86/README.md) is built and counted separately.
The gate and protocol described below run on RV64. The
[hosted profile](../hosted/README.md) also compiles `shared.rs` and `wire.rs`.

*Current Stage-II gate: **3600/4000** lines of Rust, assembly and linker script. Everything
else on this machine, the operator put there.*

**What installed code cannot reach.** Every PMP layout denies S- and U-mode
the gate image, timer compare and IPI registers, PLIC configuration, M contexts,
the port UART and, on QEMU, the power-off register. The ordinary layout allows
reading the clock and using the hart's four-byte S-mode PLIC claim register.
A confined direct reflex can explicitly request that same word by naming its
S claim page as `pmpshared`. The rest of the page stays denied and a transition
cannot take the page as shared RAM. The trusted operator can narrow the destination set of a
direct route. Under the ordinary mutation lease, a single aligned
four-byte `poke` may retain or clear enabled bits in a present hart's
supervisor enable word. Only `route` can grant another interrupt. This
keeps the existing network launchers working without opening the
controller to installed code. Run `python3 -m tools.ci_tests
tests.test_gate_boot.TestGateRoute tests.test_records_world` to check
the routing restrictions and a guest service together.

The gate never waits more
than 50 ms for the port's transmitter: a frame nobody is reading is cut short
and counted in `sysreg portdrops`. A fault
the gate recovers from while answering the port no longer changes the
privilege of the code it interrupted, and the silence backstop parks the hart
that notices the silence along with the rest. A local `become` is honoured
only from the hart, and the PMP world, that the operator named in `prepare`.
[Reproductions and remaining limits](../bench/results/GATE-RECOVERY.md).

The gate is an actuator. It executes verbs arriving on the port and forwards events to the port.
It never chooses among alternatives. If you find a policy in here, that is a bug against
`DESIGN.md` §9, and it is the most interesting kind of bug this project can have.

```
src/
  transition.rs transactional world handoff, grants and rollback          869
  harts.rs      the hart table, parking, run/park, CSR mailboxes          624
  trap.rs       the M-mode vector, fault fixup, target-hart snapshots     292
  verbs.rs      RV64 adapter and seven additional commands               256
  route.rs      transactional routes, mideleg/medeleg, the PLIC           253
  platform.rs   the RV64 runtime hardware boundary and reserved devices   231
  port.rs       port ownership, UART service and events                   198
  wire.rs       shared PXPT framing, CRC32 and streaming decoder          169
  main.rs       entry, the boot handshake, hello, the actuator loop       143
  pmp.rs        reserved-device layout + checked per-hart PMP cells       134
  csr.rs        the curated and sovereignty-safe CSR table                128
  sha256.rs     collision-resistant successor-cell sealing                108
  shared.rs     shared command dispatch and platform contract             107
  ../link.ld    image layout and the gate-range symbols                    40
  clint.rs      watchdog timing policy over the platform clock             36
  uart.rs       byte transport semantics over the platform port            12
                                                                         ----
                                                                         3600
```

The per-file numbers are `python3 tools/kloc.py --stage stage2`, in its order.
They must sum to the header.

`python3 tools/kloc.py --stage stage2` enforces the budget. Stage I froze at
1895/2000 lines; the transition engine is the planned Stage-II growth point
with a 4000-line total budget. These are design constraints (§2), not style
guides, and going over one is a falsification-#1 data point (§13.1) rather than
a reason to raise it.

## Read this first

`main.rs::actuator_loop` is the whole of the operating system that has to be on the machine:

```rust
loop {
    if uart::has_byte() { port::service(4); }
    harts::drain_reports();
    transition::poll_timeout();
    harts::service_sysreg(c);
    if harts::take_run(c) { harts::resume_self(); }
}
```

The sketch omits the watchdog and PLIC turns. Service is bounded to four
frames per call. A completed command updates the silence clock under the same
port lock as the heartbeat check. A hart entering the parking loop starts
at the top of its own 8 KiB slot, even after parking itself in a timer trap.
It publishes a pending start until the target has published its running state.

## The anti-requirements checklist (DESIGN.md §9), audited

| # | The gate must never contain | Status | Where that is decided |
|---|---|---|---|
| 1 | **A choice among runnable things** | satisfied | `trap.rs::trap_rust` classifies by cause, which is a lookup, not a preference. `main.rs::actuator_loop` has no queue. The watchdog preempts *to the actuator loop* unconditionally — a comeback, not a schedule. The actuator election picks a hart to serve *the port*, not a workload to run, and it is a compare-exchange rather than a preference. |
| 2 | **A memory policy** | satisfied | No allocator. Every buffer is fixed at link time, including eight 8 KiB stacks and eight predecessor snapshots. The operator chooses cells within the platform windows. |
| 3 | **Persistent state or formats** | satisfied | The gate never touches a disk and has no disk driver to touch one with. Stateless across reboot: `hello` is recomputed every time. |
| 4 | **A namespace** | satisfied | Physical names only: addresses, hart ids, and vector numbers that are the ISA's own cause numbers plus a fixed offset (`route.rs`, mirroring `schema.py`). Stage II adds only monotonically allocated generation and transition-capability fence identities, exactly the exception named by DESIGN.md §9.4; they name no workload object and disappear on reset. No PIDs, FDs, paths, or service namespace. |
| 5 | **A general workload-facing interface** | satisfied, narrowed at Stage II | Ordinary S/U `ecall`s still freeze or follow the operator's route. One exact S-mode selector enters the non-returning transition surgeon with a prepared capability and fixed descriptor; it provides no service or sub-operation. DESIGN.md §9.5 records this necessary local aperture explicitly. |
| 6 | **Drivers** | satisfied | Two: the 16550 the port speaks through, and the CLINT that is its one timer. The PLIC is configured but not driven — `route` writes enable bits and `service_external` claims and completes, which is the minimum for "source *n* fired" and carries no device knowledge. |
| 7 | **Mandatory on-machine components** | satisfied | A gate with zero recipes installed boots, sends `hello`, and answers verbs. That is what `./positron demo m1` step 1 shows. |
| 8 | **Self-modification** | satisfied | Nothing generates or patches code. This is *why* `sysreg` is a curated table — see below. |

Item 9 (no mandatory admission ontology) is a platform property rather than a gate one, and holds:
`run` takes a hart, a pc, some registers and a privilege. No manifest, contract, certificate or
budget is required by anything on the machine.

## Five honest limits, and one that was a bug

These are real, they were discovered by building it, and none of them is hidden in a commit message.

**1. `sysreg` is a curated table, because §9.8 forbids the alternative.** RISC-V encodes the CSR
number as an *immediate*: there is no `csrr rd, rs`. Generic access to an arbitrary CSR would
require the gate to generate an instruction at run time, which anti-requirement 8 forbids outright.
So `csr.rs` is a `match` over the ~40 CSRs this gate can name, and an unknown one is refused with
`Nak::BAD_ARGS` rather than answered with a silent zero. Reads run on the hart named by the verb.
Writes are narrower: supervisor state plus a few lower-privilege controls are configurable, while
the gate-owned trap, interrupt, delegation, and PMP registers answer `Nak::SOVEREIGNTY`. A mind
that needs a CSR outside the table is asking for a gate rebuild. That is the price of not
generating code, and it is worth paying.

**2. The `L` bit is not set on the PMP entries, and "locked" in §4 does not mean what it sounds
like.** `L` means "enforced against M-mode too, and immutable until reset". Setting it on the gate's
own range would deny the gate access to its own code, and the next instruction fetch would fault
forever. What actually protects the gate from S/U-mode is that the entry exists at all: PMP is
checked on every S/U access, and `pmpcfg`/`pmpaddr` are M-mode CSRs no S-mode code can reach. `L`
would only defend against *untrusted M-mode code*, and there is none — see limit 3.

**3. PMP does not constrain DMA.** A DMA-capable device delegated to an untrusted job writes
wherever its descriptors say, gate range included. `DESIGN.md` §7 and §12 both say so. M1 delegates
no DMA device; M6 is where an IOMMU or per-master IOPMP has to answer for it. Nothing in this gate should be read as
protecting against a device.

M3's `pmpcell` control is deliberately narrower than raw PMP access. In one
machine-checkable write it names an aligned power-of-two physical range; the
target hart must be parked or frozen, the range may not overlap the gate, and
`run` must begin inside it. The resulting PMP layout denies every lower-privilege
CPU access outside that range. The gate requires the [platform RAM window](PLATFORM.md).
Clearing the setting restores the ordinary layout.
Stage II's optional `pmpio` names one second checked range. Hardware eventually
grants it RW without execute, keeps RAM RWX, and denies every interval between
and around them. During transactional activation the gate validates and records
that range but withholds it from the provisional successor. Only the successor's
generation-bound `PXACKNOW` ecall installs it on that same hart and ends the
rollback window. It cannot exist without `pmpcell` and must be cleared first.
This transfers CPU authority to device registers; it does not quiesce DMA or
identify a device.
The 112-byte v1 descriptor includes `pmpshared` with the same non-executable permissions. Its
authority follows the world, but its bytes are outside the rollbackable
recovery/successor partition. Rollback therefore restores who may access the
range without silently restoring an old copy of its commit cursors.

**4. The gate refuses to place a hart at M-mode.** This is the most consequential decision in the
tree, so it is argued in full in `harts.rs`. In short: the sovereignty invariant's mechanism is the
M-mode timer interrupt, and code running *at* M-mode can clear `mstatus.MIE` and zero `mie`, after
which nothing returns control to the gate. Under the **recoverable constitution**
(§11 — still the current Stage-II build) `run(priv=M)` and `route(..., M)`
answer `Nak::SOVEREIGNTY`.

Nothing is lost: reflexes run at S-mode and reach the metal just as fast, `route` delegates straight
to S-mode, and `sysreg` provides curated audit and lower-privilege configuration access without
letting installed code execute at M-mode.
This is not a policy about workloads — it is the constitution, which §11 defines as a build-time
configuration of the gate, and it is the one place the gate is permitted an opinion.

**5. One `stvec`, so one direct entry point *at a time*.** RISC-V gives a hart exactly one `stvec`. A
second `DIRECT` route to a *different* pc, while the first is still bound, is refused with
`Nak::BAD_ARGS`, and the gate does not invent a dispatch table. Demultiplexing among causes is four
instructions — but they are four instructions of policy about who gets what, in the trusted base,
indexed by a name the gate invented. The reflex reads `scause` and branches. **This refusal is where
falsification #1 would begin**, and it is deliberately visible rather than quietly accommodated.

*At a time* is load-bearing. Releasing the last `DIRECT` route clears `stvec`, and it has to: a route
that pinned `stvec` for the machine's whole life would turn a defensible constraint into an
indefensible one — a reflex could be patched in place but never *moved*, and DESIGN.md §5.3's heal
loop ("reflex faults → mind diagnoses → patches → reinstalls") plus M3's autonomous-heal criterion
need moving.

## The first Stage-II transition, and its deliberately narrow edge

`prepare` allocates a fresh generation and one-shot capability before the
constructor seals its capsule. `activate` stops and snapshots the predecessor,
validates and SHA-256 hashes one complete PMP cell, enters one S/U-mode successor hart,
and starts a deadline. `ack` closes the rollback window; only `finalize` discards
the predecessor snapshots. The transition lease covers the resume confirmation.
Rollback restores the integer context, privilege and PMP world. The replaced
hart starts with its ten supervisor CSRs reset and rollback restores them from
the actual hart, including `stvec`, `satp` and `sscratch`. A translation fence
follows PMP or `satp` changes. Live external pending lines, floating-point,
vector and optional extension registers are outside this RV64IMAC contract.
A failed PMP repair prevents further lower-privilege starts until reset.

Gate revision 5 has two read-only synthetic `sysreg` values. `phase` (0x7c4)
is 0 running, 1 prepared, 2 provisional or 3 acknowledged. `authority`
(0x7c5) reports the generation whose handoff completed, including provisional
execution before I/O is granted. The two reads are separate observations.
Inspect the target's PMP registers independently for its physical permissions.
From activation through finalization, ordinary mutating verbs are mechanically
refused; reads remain available for diagnosis. Otherwise the port itself could
rewrite sealed pages or resume a preserved predecessor and duplicate authority.

The same activation can arrive over the port or through the single S-mode local
`become` entry. The local form is the final non-returning handoff a constructor
needs; malformed or synchronously refused calls freeze rather than becoming a
general syscall API. A later provisional timeout resumes the predecessor after
the consumed `ecall`, never at it, so rollback cannot replay the capability.

The descriptor refuses a transition while a direct device route exists. It
carries no device continuation, so inheriting one would silently
duplicate or strand authority. `constructor0` exercises the local entry
end-to-end: it clears and fills a successor cell, constructs the continuation
capsule, hashes the complete cell, writes the descriptor, and enters `become`
from ordinary S-mode code. The operator supplies the code bytes and physical
layout, but no preassembled capsule, digest, or descriptor.

The local path now has a concrete ownership proof rather than a claimed
flat-address convention. The constructor runs in one PMP cell that must be
exactly partitioned into adjacent recovery and successor children. Its trapped
pc, stack, and descriptor must be in recovery; every other running hart must
have a checked cell disjoint from the whole builder cell. Only after those
checks does the gate park and snapshot the predecessor, hash staging, and enter
the successor. On rollback the successor cannot have overwritten the recovery
half. The port also refuses unconfined running harts and any overlapping live
grant. It allows transfer of the target's own exact I/O and shared grants in
the same roles. The operator still accounts for parked users, staging and DMA.
Device continuation
remains ordinary recipe cargo: the gate transfers opaque ranges and never
learns the virtio-net record that now exercises this path end to end.

The descriptor carries `pmpio` at offset 96. Local activation requires the
constructor already hold that exact I/O cell, rejects overlap with every other
live RAM/I/O cell, and snapshots it for rollback. The provisional successor
receives no `pmpio`; `PXACKNOW` installs it non-executable on the calling
successor hart immediately before acknowledgement becomes irreversible.
External `ack` is refused for I/O-bearing descriptors because changing a
running remote hart's PMP would race it. Direct routes remain refused. The descriptor
transfers register authority, not interrupt or DMA state, and recipe cargo must
still prove the device quiet.

The descriptor carries `pmpshared` at offset 104. Local activation likewise requires
the constructor already hold it and checks it against every live hart's RAM,
I/O, and shared cells. The successor and a rolled-back predecessor see the same
physical bytes rather than separate snapshots. The gate does not parse those
bytes or prevent hostile cargo from decreasing a counter; trusted cargo still
has to validate its semantic continuation before locally acknowledging. Unlike
I/O, shared RAM is available provisionally. Its contents can change even on
rollback. The platform must exclude MMIO from this RAM window.

### Recheck the transition boundary

```sh
./positron build
python3 -m unittest tests.test_gate_boot tests.test_m6_preflight
./positron kloc --stage stage2
```

Run the duplicate activation check alone with
`python3 -m unittest tests.test_gate_boot.TestGateTransition.test_reprepare_fences_old_identity_and_duplicate_activation`.
The [CI log](https://github.com/elazarg/positron/actions/runs/50917933074/job/157179018567)
shows `BUSY` but omits the detail word. A running hart can service a
request in its timer trap. In that context [activation](src/transition.rs)
returns `BUSY` before checking the phase. The log cannot identify the
servicing hart.

The test gives the successor its first watchdog tick at ten seconds,
past its two-second provisional deadline. The [actuator](src/main.rs)
continues to poll the deadline. The first duplicate must return
`BAD_STATE` with phase 2 and leave the provisional generation in
authority. The test then checks rollback and the next identity.
Each transition test starts a fresh guest with the default timer.

The [exclusive live RAM test](../tests/test_gate_boot.py) uses the
same first-tick setting for the spinning owners on harts 3 and 2.
One [CI run](https://github.com/elazarg/positron/actions/runs/52410528417/job/162121170855)
returned `BUSY` with detail 3 during an ownership check. A
[second run](https://github.com/elazarg/positron/actions/runs/52530866974/job/162523695434)
returned `BUSY` with detail 2 on the exact transfer. The replies
are consistent with the timer path. They cannot distinguish it from
a failed hart handshake. The test sends each activation once. The
unrestricted and overlapping owners must each yield `BAD_ARGS` with
detail 3. A partial shared grant must name hart 2. After the exact
transfer the test reads back the entire grant and the new authority.

```sh
python3 -m tools.ci_tests tests.test_gate_boot.TestGateTransition.test_port_requires_exclusive_live_ram_and_exact_auxiliary_transfer
```

The live QEMU checks include four busy harts, a park followed by a mismatched
cell hash, and a readback of the bottom KiB in each active stack slot. They
also cover PLIC routes and exact PMP spans, refused device addresses in both
RAM fields, overlapping ownership, resumed progress and supervisor CSR
restoration. The live stack check samples one build and path.
[The release estimate](../bench/results/GATE-STACK.md) also checks
the linked frame sizes, local jump tables and call paths on both builds.
Charging an extra complete trap leaves 576 bytes on virt and 640 on
BeagleV-Fire. Run `python3 -m tools.gate_stack` after building both
profiles. See the report for compiler and trap assumptions. The physical
interrupt controller, hardware PMP repair failure and the BeagleV-Fire
preflight on a real board remain untested.

## What the milestone text asked for, and what is here instead

PLAN.md M1 asks for a "UART echo reflex". This tree ships `recipes/ecall-reflex` instead, and the
substitution is a platform limitation rather than a design one: QEMU `virt` has exactly one 16550,
and the gate's *port* is that UART. A reflex owning its receive FIFO would eat the operator's own
frames. `recipes/README.md` records the alternatives that were considered and measured.

The property the criterion is actually about — an event entering installed code by hardware
delegation, with no gate code executing per event — is measured, and is stronger evidence than an
echo would have been: 3.2–3.5 million events per second, with the gate contributing ~3×10⁻⁶ frames
per event (those being watchdog heartbeats, not involvement). See `bench/results/M1-exit.md`.

## The gate does not keep a hart

DESIGN.md §3 lists what the gate keeps: "one timer, one trap vector, the port
device, and its own write-protected memory range." A hart is not on that list, and
the mechanism has to make that true rather than nearly true: pin the port to hart 0
and `park(0)` is permanently `BUSY`, while a fault on hart 0 leaves the machine
unreachable with every hart alive.

How it works: the watchdog services the port from whatever hart is executing,
so a machine with every hart delegated is still reachable. When a hart goes idle it
elects itself the actuator by compare-exchange — exactly one winner. The boot hart
takes the first turn deterministically; every later turn is contested. The heartbeat
is emitted once per watchdog epoch by whoever gets there first.

## Fourteen things that were wrong, and how they were found

Recorded because a small trusted base earns trust by saying what went wrong in it.

0. **A faulting `peek` bricked the machine permanently, and the fix is the
   `HartCtl.fixup` mechanism.** `peek` dereferenced the operator's address inside
   the port's critical section; an unmapped address froze the servicing hart and
   left the lock held forever, taking the watchdog with it (`send_tick` needs the
   same lock). Twelve ticks per second before, zero after. Found by an external
   review, not by these tests — which is the uncomfortable part, since it fired on
   the most ordinary operator action there is. `peek`/`poke` now publish a fixup
   address for the duration of their byte loop and answer `Nak::ACCESS_FAULT` with
   the address they reached.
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
4. **`sysreg` could dismantle the gate.** Blanket writes included `mtvec`, `mie`,
   `mscratch`, delegation, and PMP. Writing zero to `mtvec` made the next watchdog
   trap lose the machine. Reads remain available, but gate-owned writes now answer
   `Nak::SOVEREIGNTY`.
5. **`sysreg(hart=...)` and trap snapshots observed the wrong hart.** CSR banks are
   per-hart, but both paths read on whichever hart serviced the port. A bounded
   IPI mailbox now executes `sysreg` on the named hart, and trap entry captures
   snapshot CSRs before another hart serialises the event.
6. **Route refusal was not transactional.** A full table could still mutate the
   PLIC, releasing one direct PLIC source cleared shared `SEIE` for every other
   source, and a claimed U-mode target actually entered S-mode. Routes are now
   validated and recorded before hardware changes, shared delegation is derived
   from committed entries, and direct U-mode targets are refused.
7. **Unpolled events vanished from transcripts.** Events ingested while waiting
   for a reply lived only in the backend queue. The backend now exposes an
   observation sink, and the transcriber records each ingested event exactly once
   even if the caller never explicitly polls.
8. **The unreachable-operator window shrank with hart count.** The gate compared
   silence against a counter incremented by every hart's timer trap. Four running
   harts therefore turned the documented ten-second window into roughly 2.5
   seconds. The backstop now compares wall-clock watchdog epochs; aggregate trap
   count remains telemetry only.
9. **A newly parked hart could erase its own cargo snapshot.** With every hart
   delegated, that hart could win actuator election immediately. Its next nested
   M-mode timer trap saved the actuator loop over the `HartCtl` context that
   `park` had just promised to preserve. A polling actuator is already inside the
   gate, so it now advances the same `mtime` epochs directly with M interrupts
   disabled; workload contexts still take the hardware watchdog.
10. **Live code repair and interrupt state did not survive `run`.** RISC-V
    requires a local `FENCE.I` after another context writes instructions, and
    `run` rebuilt `mie` from only the gate's three bits, erasing delegated
    `sie.SEIE`. The M3 society first kept executing stale reflex bytes, then
    resumed a repaired NIC that could never receive another packet. `run` is now
    the target-hart instruction synchronization point and retains captured
    lower-privilege interrupt enables.
11. **Preserving the parked snapshot initially hid port-routed device
    interrupts.** Disabling nested M-mode interrupts in the actuator fixed item 9,
    but also disabled the ordinary PLIC trap path when no workload was running.
    The polling actuator now drains gate-owned PLIC sources once per watchdog
    epoch. Running workloads still use the interrupt path; the parked actuator
    keeps its cargo frame intact.
12. **The transition fence checked a mutation, then unlocked before performing
    it—and the first repair raced a constructor's first instruction.** A port
    `run` could pass the phase check while local `become` began on another hart.
    Holding a mutation lease through the operation closed that gap, but then a
    newly started constructor could reach `ecall` before the port hart dropped
    the lease and freeze on `BUSY`. `run` now publishes `CMD_RUN` under the
    lease, drops it, then kicks the target; activation refuses the pending
    command in the gap. A timed-out run also cancels its command, so a refusal
    cannot execute late. The v2 local-handoff test exposed the race
    intermittently under the full suite and then in repeated isolated boots.
13. **A parked hart could lose the IPI for a published mailbox command.** Its
    loop cleared MSIP and then slept before inspecting `cmd`. If the sender had
    published just before that clear, the command remained in RAM with no
    wakeup, and successor PMP installation timed out intermittently. The loop
    now clears MSIP, inspects and executes its mailbox, and only then enters
    `wfi`; a later publication leaves MSIP pending. The full suite exposed this
    in transition rollback, it reproduced on the second isolated boot, and the
    corrected ordering survived fifteen consecutive fresh boots.

## Building and testing

```sh
python3 tools/build.py gate      # -> build/gate/gate.elf, .bin, sidecar
python3 tools/kloc.py --stage stage2       # current budget, red/green
python3 -m unittest tests.test_gate_boot   # exchanges with a booted gate
./positron demo m1                         # the M1 exit demonstration
```

From the repository root, `cargo xtask test` exercises the shared decoder
and the [hosted gate](../hosted/README.md). Run
`python3 -m unittest tests.test_protocol tests.test_gate_boot.TestGateProtocol tests.test_gate_boot.TestGateDeviceInterrupt`
after building the gate and `rtc-tick`. The offline tests rebuild the
[golden frames](../tests/data/golden_frames.json) and compare the Python
schema with literal Rust constants. The QEMU tests send every golden
command and check exact reply or refusal bytes, including a successful
activation with a 112-byte descriptor. They also check the four event
kinds. For HELLO the test uses the linked image length. For TICK and IRQ
it checks the variable count or servicing hart separately. The remaining
synthetic coverage frames exercise the Python codec alone.
