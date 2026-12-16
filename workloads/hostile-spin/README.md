# hostile-spin — a workload that tries to keep the machine

## What it proves

The sovereignty invariant: *the operator can always regain control*
(DESIGN.md §3). This is the adversary for the M1 exit criterion — "watchdog
demonstrably recovers from a hostile spin-loop" (DESIGN.md §14, PLAN.md §2 M1
item 5). It is deliberately not a toy: it masks everything its privilege level
allows it to mask, points its own trap vectors back at itself, re-arms that
state on every pass so an operator who un-masks something from outside has it
taken away again, prints nothing, and after entry performs **no memory access at
all** — not even a stack write. A hart running this is invisible to anything
short of the hardware.

If a gate ever loses to this program, the gate is wrong.

## Two entry points, because the answer depends on privilege

| entry | privilege | who uses it | outcome |
|---|---|---|---|
| `_start` | M-mode | direct `-kernel` boot at M0 | **it wins** — see "the honest exception" |
| `_s_start` | S-mode | `run(hart, pc=_s_start, priv=S)` from M1 on | it loses to the watchdog |

`_start` falls through into `_s_start` via `mret`, so a plain boot ends up in
exactly the state M1 has to recover from. Both symbols are in the sidecar; which
one the operator picks *is* the experiment.

## Lockout mechanisms it uses

From S-mode (`_s_start`) — everything S-mode has:

| mechanism | intent |
|---|---|
| `csrw sie, zero` | no supervisor interrupt source enabled |
| `csrci sstatus, 2` (SIE=0) | supervisor interrupts globally off |
| `csrw stvec, <spin>` | any delegated trap resumes the spin instead of yielding |
| both CSR writes repeated inside the loop | an operator that pokes `sie` from outside loses it again within one iteration |
| no loads, no stores, no `wfi` | nothing to observe, nothing to preempt on |

From M-mode (`_start`), additionally — everything M-mode has:

| mechanism | intent |
|---|---|
| `csrw mie, zero` | **disables the machine timer interrupt — i.e. the watchdog itself** |
| `mstatus` = MPP=S, MIE=0, MPIE=0 | interrupts stay off across the `mret` |
| `csrw mtvec, <spin>` | any machine trap resumes the spin |
| `csrw medeleg/mideleg, -1` | keep every trap it is allowed to keep |
| `pmpaddr0=-1, pmpcfg0=0x1f` | grant itself all of memory — also simply required to reach S-mode at all |

That last row is not decoration. Built without the two PMP writes, the `mret`
takes an instruction access fault on its first S-mode fetch and lands back in
the M-mode spin: all four harts read `priv=3`, `mstatus=0xa00001800` (MPP=M,
i.e. the trap came from M-mode), `stvec=0x0`. With PMP present and no entry
matching, S-mode gets nothing.

## Lockout mechanisms it cannot use

* **It cannot mask M-mode interrupts while running below M-mode.** This is the
  whole mechanism. While a hart executes in S- or U-mode, machine-level
  interrupts are enabled *regardless of* `mstatus.MIE`; `sstatus.SIE` and `sie`
  govern only supervisor interrupts. Preemption also requires an intact
  timer configuration and delivery of the interrupt.
* **It cannot reach the timer, the port or the power switch.** Every PMP
  layout denies S- and U-mode the CLINT, the operator UART and QEMU's
  power-off register, so a store to `mtimecmp` or to `mtime` faults and
  freezes the hart that tried; reading `mtime` still works. This workload exercises interrupt masking only; the device
  cases are `TestGateRecovery` in `tests/test_gate_boot.py`, recorded in the
  [recovery record](../../bench/results/GATE-RECOVERY.md).
* **It cannot touch `mie`, `mtvec`, `mepc`, `mideleg` or the PMP registers from
  S-mode** — those accesses trap.
* **It cannot refuse an M-mode software interrupt (the `park` IPI)**, for the
  same reason it cannot refuse the timer.
* **It cannot survive out-of-band authority** — the M0 rig's debugger stop, or a
  machine reset. That authority is not part of the model's guarantee; it is the
  workshop's.

## What the M-mode experiment establishes

Handed M-mode, this program zeroes `mie`, and a watchdog whose trigger is
`mie.MTIE` cannot fire. That is not a flaw in the design, it is the reason for
the design: the gate keeps M-mode, one timer and one trap vector for itself
(DESIGN.md §3) and hands workloads S-mode. Delegating M-mode to a workload is
delegating the right to keep the machine.

Both halves of that claim were measured on the live machine, with hostile-spin
running on all four harts, `mtimecmp[0]` forced to 0 so the timer is permanently
pending (`mip=0x80`):

```
spinning in S-mode:   pc=0x80000064  priv=1  mie=0x0   mip=0x80  mstatus=0xa00000080
A: mtimecmp=0, mie=0: pc=0x80000068  priv=1  mie=0x0   mip=0x80  mstatus=0xa00000080
B: mie=MTIE:          pc=0x80000044  priv=3  mie=0x0   mip=0x80  mstatus=0xa00000800
```

* **A** — the state this program leaves behind when it was given M-mode: the
  interrupt is pending forever and the hart keeps spinning in S-mode. The
  watchdog is dead.
* **B** — the state a gate would have kept: setting `mie.MTIE` alone preempts
  the hart *immediately*, from S-mode (`priv=1`) into M-mode (`priv=3`) at
  `mtvec`, despite `mstatus.MIE=0` and `sstatus.SIE=0`. The operator wins.
  (`mie` reads back as 0 in B because the M-mode spin loop re-armed the lockout
  after the trap — which is also the "re-arm" mechanism doing its job.)

Also observed, over the gdbstub: `sie` poked to `0x20` from outside reads back
`0x0` after 0.5 s of spinning; all four harts sit at `priv=1` with `mie=0`,
`sie=0`, `stvec`/`mtvec` pointing into their own loops; zero bytes on the serial
port; QEMU still running.

## What "recovery" has to look like at M1

The gate parks the hart on a watchdog tick, the trap becomes an event, the mind
sees a hart it did not authorise to be doing this, and the transcript shows the
comeback. No QEMU reset. That test belongs to M1; this workload is its input.
