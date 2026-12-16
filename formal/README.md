# Formal mechanism models

This directory models the small machine-side mechanisms whose correctness is
part of POSITRON's claim. It does not prove that a successor workload is useful,
that a model chose well, or that QEMU implements RISC-V correctly.

The M5 transition engine and its recoverable constitution have two models.

- `Positron/Transition.lean` is an executable state machine for
  `prepare/activate/ack/finalize`, deadline rollback, and authoritative commits;
- `lake build` checks that every reachable state has one phase-consistent
  authoritative world, a provisional predecessor remains reserved, activation
  requires all four structural checks, failed generations and capabilities are
  not rewound, prepared candidates can be abandoned without consuming their
  numbers again, provisional worlds have no external-effect authority, and any
  two accepted external commits receive strictly increasing sequences across
  arbitrary intervening steps, including rollback.
- `Positron/Sovereignty.lean` places that protocol inside a runtime that keeps
  gate memory, the M-mode timer/trap vector, and the operator port as independent
  reserves. It proves every accepted transition preserves those reserves and,
  if physical time advances and the reserved M-mode timer interrupt is
  delivered, an actuator opportunity occurs within one configured watchdog
  period from every well-formed state.

The model intentionally keeps `authority` as a separate state field instead of
deriving it from the phase. The preservation proof therefore checks that each
transition updates authority correctly rather than making the theorem true by
representation alone.

Descriptor v3 maps trusted cargo's commit cursors into a shared physical cell
whose bytes are not restored with predecessor RAM. `nextCommit` remains a
semantic monotonicity assumption: the concrete gate does not parse device
records or allocate packet sequences. The concrete enforcement corresponding
to `effectsEnabled`, however, is now present: activation withholds descriptor
I/O authority, the successor validates its semantic state using RAM, and only
its generation-bound local acknowledgement installs MMIO while ending rollback.
The theorem `provisional_cannot_commit` makes that boundary explicit.

The sovereignty liveness result also has an explicit boundary. Lean proves the
gate/runtime implication, not the hardware premise: it cannot establish that
silicon advances `mtime`, delivers M-mode interrupts, or lacks a hidden firmware
layer. Concrete correspondence is:

| Model field | Gate mechanism |
|---|---|
| `gateMemoryProtected` | `pmp::lock` and refusal of gate-overlapping cells |
| `machineTimerOwned` | `clint::arm` and a clamped `tick` program the timer. Every PMP layout denies S/U `msip` and `mtimecmp` and makes `mtime` read-only (`platform::RESERVED`), tested on QEMU. |
| `machineTrapVectorOwned` | M-mode `mtvec`; installable code is U/S only |
| `operatorPortOwned` | `trap::watchdog` services the UART port. Every PMP layout denies S/U the UART, tested on QEMU. |
| candidate recovery path | U/S privilege, absent direct routes, bounded deadline |

The live transition test observes a heartbeat while a provisional successor is
still fenced, then observes automatic rollback and resumed predecessor progress.
The [implementation review](../REVIEW.md#1-restore-operator-control)
records failures of timer and port ownership in the default RV64 layout.
The theorem applies to the modeled transitions. Its application to the
running gate depends on establishing those ownership premises.

[Servo.lean](Positron/Servo.lean) models arbitration over untrusted proposals. It covers output bounds, stale tickets, permit and deadline failure, and the four-sample qualification threshold. Timing, plant identification and compiled firmware are measured separately in QEMU.
