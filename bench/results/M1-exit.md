# M1 — Gate. Exit report.

PLAN.md §2 M1 exit criterion:

> boot→`hello`; echo reflex works with zero gate involvement per interrupt; hostile reflex recovered
> without QEMU reset; transcripts replay.

**Met**, with one documented substitution (the reflex's device — see below). Reproduce with
`./positron demo m1`; regression net is `python3 -m unittest tests.test_gate_boot` (74 tests).

- environment: QEMU 10.1.0 `-M virt` RISC-V64, 4 harts, 1 GiB, `-bios none`
- post-M3 Stage-I freeze: **1895 lines** of Rust + assembly, budget 2000;
  the M1 exit artifact and count table below remain 1801
- artifacts: `m1-exit/transcript.jsonl`, `m1-exit/port.bin` (every byte in both directions),
  `m1-exit/verdict.json`, `notes/m1-gate/ledger.json`
- [Host CI at 765301f](suite-765301f.json) reported 974 tests with 214 skipped.

## What the gate is

| file | | lines |
|---|---|---|
| `port.rs` | framing, CRC32, resynchronising decoder, every event | 344 |
| `harts.rs` | hart table, parking loop, run/park, actuator election | 390 |
| `trap.rs` | the M-mode vector, and the fault fixup for operator-supplied addresses | 246 |
| `route.rs` | route table, `mideleg`/`medeleg`, PLIC | 241 |
| `verbs.rs` | dispatch of the eight verbs | 192 |
| `main.rs` | boot handshake, `hello`, actuator loop | 119 |
| `csr.rs` | curated CSR table for `sysreg` | 137 |
| `clint.rs` `uart.rs` `pmp.rs` `platform.rs` | the one timer, the port's transport, PMP, four addresses | 132 |
| | **total** | **1801** / 2000 |

`gate/README.md` carries the §9 anti-requirements audit item by item, plus the honest
limits.

## The headline measurement: a reflex on the metal

`route(16+9, DIRECT(reflex, S))` sets one bit in `medeleg` and writes `stvec`. After that:

| | |
|---|---|
| events serviced by the reflex | **3,394,897** in 1.0 s |
| rate | **3.22 M/s** |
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

**Since then the device path has been demonstrated too.** `recipes/rtc-tick` binds PLIC source 11 —
the goldfish RTC `virt` has anyway — so the whole chain runs: RTC alarm → PLIC → `mideleg(SEIE)` →
`stvec` → reflex → `sret`, **99 interrupts serviced in 2.0 s with zero `irq` events and zero traps
reaching the gate**. The specific *peripheral* in the milestone text is still the 16550, and still
cannot be it while the port lives there; option (2) in `recipes/README.md` is how that would change.

Writing it was worth more than the demonstration. `route`'s PLIC arm had never been executed by
anything — `vec_plic` appeared in no test at all — and two bugs in the trusted base came out of
running it:

* **`poke` could not reach a word-only device.** MMIO was byte-at-a-time, on the reasoning that some
  registers fault on the wrong width. True, and backwards here: the goldfish RTC accepts *only*
  4-byte accesses, so arming the one interrupting device on the machine was impossible. `peek`/`poke`
  now use the width the address and length imply — a 4-aligned 4-byte request *is* a word access —
  which is mechanism rather than policy, and which M2's virtio work would have needed immediately.
* **`route(vec, PORT)` for a device source could never deliver.** `mie.MEIE` was never enabled, so
  the gate could not take a machine external interrupt and the `IRQ_M_EXT` arm of its trap handler
  was dead code. Found by a test that routed a real device to the port and got silence.

Both directions are now tested: `TestGateDeviceInterrupt` asserts that a `DIRECT` route reaches the
reflex and *not* the gate, and that handing the same source back to the port makes the gate see it —
same device, same wire, opposite decision, which is what makes the first result evidence rather than
the device merely not firing.

## Replay

26 commands re-executed against a freshly booted gate, no divergence, **two named
nondeterministic regions** and 4 tolerated observations.

The two named regions are `/chosen/rng-seed` (QEMU regenerates it every boot) and
the `ecall-reflex` counter (it counts events serviced in a wall-clock second, so no
two runs agree and none should). Naming them is what lets everything else be
compared loosely only where it must be, instead of dropping to a mode that tolerates
every observation. M0's demo reaches zero tolerated the same way.

**Neither demo runs `strict`, and the reason is the same in both.** This one parks
its ecall caller *mid-computation*, and that hart's `a0` holds the reflex's running
count at the instant the interrupt landed; M0 parks hart 0 in `hello`'s `wfi` loop.
A `park` snapshot is not a byte range that can be named — it is a moment, and the
moment is on the mind's clock. DESIGN.md §16 states the limit plainly: "the
transcript replays *operations* exactly; *decisions* may not replay."

So both run `strict=False`, everything nameable is named, and what remains tolerated
is park snapshots rather than every observation the session made. M0's demo reaches
zero that way; this demo reaches 4.

**What this evidence used to be worth.** The first version of this line said "8
observation mismatches tolerated" and meant less than it appeared to: `_await_event`
returned on the first matching event and discarded the rest of the batch, and since
the gate ticks every 100 ms a wait for a `tick` reliably swallowed any `trap` beside
it. Both of this demonstration's traps — the entire heal-loop result — were being
reported as never having happened, and then forgiven as observation mismatches. A
green replay did not mean the machine faulted where it was recorded faulting.

Fixed three ways: drained events are queued rather than dropped, so a later record
can claim them; a missing discrete event is a divergence in **both** modes; and
`uart`/`tick` are marked as *streams* rather than discrete events, since how many of
them a run produces depends on when the harness looked and not on what the machine
did. Verified: both traps are now claimed, and a transcript naming an event the
machine cannot produce fails in both modes.

## Two critical bugs found *after* this report first claimed the milestone met

Recorded here rather than quietly patched, because the first version of this
document asserted the sovereignty invariant was mechanical while it was breakable
by one ordinary verb. An external review (`REVIEW.md`) found both; both are now
fixed, regression-tested in `tests/test_gate_boot.py::TestGateSurvival`, and cost
the gate 129 lines.

**1. A faulting `peek` bricked the machine permanently.** `verbs::peek`
dereferenced the operator's address from *inside the port's critical section*. An
unmapped address raised a load access fault, `trap_rust` froze the servicing hart,
and the port lock was never released because `freeze` never returns. Two things
died together, and the second is worse: the watchdog stopped too, because
`send_tick` needs the same lock. Measured — twelve ticks in the second before,
**zero** after, no reply ever again. QEMU alive, socket open, decoder clean,
machine gone.

It fired on the single most ordinary operator action there is: probing an address
you are not yet sure about, which is DESIGN.md §8 step 1. And the M0 puppet
survives the identical call, so a workshop transcript that probed address space
would have bricked the gate on replay — a direct hit on PLAN.md §1's promise that
one verb API drives both backends.

The fix is mechanism, not policy, so it costs nothing against §9: `peek`/`poke` now
publish a fixup address in `HartCtl.fixup` for the duration of their byte loop.
`trap_rust` sees it, resumes at the fixup instead of freezing, and the verb answers
`Nak::ACCESS_FAULT` carrying **the address it got to** — which makes a fault an
*answer* rather than a failure, and lets a mind binary-search its own memory map.
Verified: `peek(0xc0000000 - 8, 32)` reports the fault at exactly `0xc0000000`,
where this machine's RAM ends.

**2. The gate depended on hart 0 but handed it out on request.** Only hart 0 ran
the actuator loop and only hart 0 emitted heartbeats, yet `run` accepted hart 0
without comment. So `park(0)` was permanently `BUSY` — the gate refused to park the
hart servicing the port, and no other hart ever serviced it — and a fault on hart 0
killed the machine outright, with every hart still alive and nobody polling the
UART.

DESIGN.md §3 enumerates exactly what the gate keeps: "one timer, one trap vector,
the port device, and its own write-protected memory range." A hart is not on that
list, and `gate/README.md` boasted the gate needs none. The boast was false.

It is true now: the last hart to go idle elects itself the actuator, by
compare-exchange so exactly one wins. The boot hart takes the first turn
deterministically and every later turn is contested. The heartbeat is emitted per
watchdog *epoch* by whichever hart gets there first, so it no longer depends on
hart 0 existing. Verified: hart 0 faults, another hart picks up the port, ticks
continue, `park(0)` succeeds, and the hart runs again.

A third item from the same review, less severe but worth naming: **a reflex could
never be relocated.** The first `DIRECT` route pinned `stvec` for the machine's
lifetime, and routing every vector back to the port did not release it — so the
heal loop of DESIGN.md §5.3 worked for patching a reflex in place and not for
moving it, which M3's autonomous-heal criterion needs. Releasing the last `DIRECT`
route now clears it.

## Three bugs found during implementation, and how

A 1.8 kloc trusted base earns trust by saying what went wrong in it. All three were found by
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

The gate grew from 1406 to **1801** lines across this milestone's three rounds of bug-fixing. PLAN.md §3
W2 says any growth outside M1 and M5 is a falsification-#1 data point, so it is counted every time:

| round | lines | what was added |
|---|---|---|
| first draft | 1406 | — |
| implementation fixes | 1425 | the `mstatus.MPP` nested-trap check, delegation-sync bookkeeping, the actuator-loop bitmask |
| post-review fixes | 1554 | the `peek`/`poke` fault fixup (~60), actuator election and `park(self)` (~45), epoch heartbeat and `stvec` release (~24) |
| sovereignty/consistency review | 1801 | per-hart CSR mailboxes and snapshots, protected gate-owned CSRs, transactional/refcounted routes |

All of it is mechanism: fault recovery, mutual exclusion, and per-hart CSR
bookkeeping. None of it decides anything on anyone's behalf, and the §9 audit in
`gate/README.md` was re-done against the new code rather than carried forward. But
the 199-line margin is now narrow. The honest reading is that a trusted base whose
job is to always come back costs materially more than the first draft assumed.

## The abstraction inventory, published as three things

DESIGN.md §14 asks for "abstraction inventories per deployment", and §2's inventory
is a property of the *machine*. So the **measured** list — computed from the
transcript by `tools/inventory.py` — is the metric: it is the only artifact that
cannot be wrong about what happened.

The ledger's list is not a competing answer to the same question. It is what the
operator *believed* it installed, and the two are written in different vocabularies
on purpose: the transcript knows physical names (`code@0x80000000`), the ledger knows
what they were for (`hello-wiring`).

Which makes the gap worth publishing rather than reconciling away. A persistent
difference between intent and transcript is exactly the confidence inflation
falsification #7 predicts, and `harness/notes.py::check_against_transcript` is what
detects it — a ledger claiming a reflex the transcript never poked is a mind fooling
itself. It is now an exit check in both demos.

| | |
|---|---|
| measured (the §14 metric) | `{reflex:exception:ecall-s, code@0x80100000, code@0x80100040, code@0x80100080, code@0x80200000, watchdog@100000us}` |
| declared intent (the ledger) | `{ecall-reflex}` |
| intent vs transcript | no gap |

## Open at M1

- **The reflex device** (above). `rtc-tick` or PCI serial.
- **The gate spins when idle.** The actuator loop polls the UART rather than sleeping, because the
  gate never enables the 16550's interrupt for itself — which is what keeps UART0's PLIC source
  available to `route`. The cost is one hart at 100% host CPU on an idle machine. The alternative
  is that the operator waits up to a watchdog period for every verb. Fixable with a UART interrupt
  routed to the gate at the price of that source; not fixed, and stated.
- **The unreachable-operator backstop demands a keepalive**, and that obligation belongs in the
  design's §3 rather than only in the code. §3 promises that "if the operator is unreachable for N
  ticks, all harts park"; the gate cannot distinguish an operator that is gone from one that is
  thinking, so the mind has to say something. `GatePortRig` sends a `sysreg mhartid` — a read, so it
  cannot mutate the machine behind the transcript's back — at an interval *derived* from the period
  the gate reported (`tick_us × UNREACHABLE_TICKS × ¼`). A hardcoded interval was wrong at every
  period but the default: at `TICK_MIN_US` the window is 100 ms, and a 2 s keepalive would have had
  the gate park the machine while the mind was mid-thought.
- **No measurement of steady-state overhead against a baseline.** That is M2, and it needs the Linux
  comparison rig.

## Correction note, 2026-12-16

The recording this report describes is the sixth published under `m1-exit/`:
the transcript, `port.bin`, verdict and logs were each replaced by five later
re-runs. The [experiment index](EXPERIMENTS.md#raw-artifacts-rewritten-after-publication)
lists the commits, so each earlier version can be recovered from git. The exit
evidence is one demo run; its replay tolerated four observation mismatches in
non-strict mode, as `m1-exit/verdict.json` records.
