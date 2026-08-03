# ecall-reflex — the operator deciding this machine should have a syscall

## What it proves

That `route(16+9, DIRECT(pc, S))` puts installed code on the metal with the gate
executing nothing per event. An exception is the easiest place to check that
claim honestly, because no device sits in the way: after the route, the gate has
set one bit in `medeleg` and written `stvec`, and every subsequent `ecall` goes

```
CPU → stvec → _reflex → sret
```

Measured by `./positron demo m1`: **3.36 M events/s, with ~3.7e-06 gate frames
per event** — the counter climbs by millions per second while the gate's
transcript shows nothing but watchdog ticks. If the gate were forwarding, the
rate would be bounded by the port instead.

`rtc-tick` measures the same property through a real device interrupt and the
PLIC. Both are worth having: this one isolates the claim from the device.

## Why this and not the "UART echo reflex"

PLAN.md M1 asks for a UART echo reflex, and this is deliberately not that. QEMU
`virt` has exactly one 16550 and the gate's *port* is that UART, so a reflex
owning its receive FIFO would eat the operator's own frames — the operator would
install it and immediately lose the ability to say "stop". `recipes/README.md`
records the substitution and the two proper fixes in full.

## The ABI, chosen here and nowhere else

`a7` selects the operation, `a0` returns. Operation 0 returns the call count;
anything else returns `-1`. That is the whole interface, it exists only because
this reflex says so, and the next workload may negotiate a different one
(DESIGN.md §7: "an app states its needs; the operator wires exactly that").

`COUNTER` is a plain `u64` at **entry + 0x100**, named in the sidecar. The
operator reads it with `peek`; there is no channel and no protocol, because a
counter the mind can read directly does not need to be wrapped in one.

## What it clobbers

`t0`–`t2`, saving nothing. It is entered from a context the same operator
installed — the demonstration's `_caller` loop keeps nothing in those registers
across an `ecall`. A reflex serving code the operator did *not* write would have
to save and restore, and would be longer. Making that trade per reflex is the
point of not having a kernel.

It also advances `sepc` by 4 before `sret`, because `sepc` points *at* the
trapping instruction and returning to it would trap forever.

## Assurance: `tested`

It ran in the workshop and did what it was supposed to, and `./positron demo m1`
re-measures it on every run. Not proved, not isolated: a bug here is a bug in
S-mode code that the gate can still park and freeze, which is the recoverability
the gate actually guarantees.
