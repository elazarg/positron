# rtc-tick — a device interrupt entering installed code

## What it proves

That `route(vec, DIRECT(pc, S))` puts a reflex on the metal for a **device**
interrupt, not just an exception — the whole chain, with the gate executing nothing
per event:

```
RTC alarm → PLIC → mideleg(SEIE) → stvec → _rtc_reflex → sret
```

Measured: **99 interrupts serviced in 2.0 s** at a 20 ms period, with **zero `irq`
events and zero traps** reaching the gate. `tests/test_gate_boot.py::TestGateDeviceInterrupt`
asserts both halves — that a `DIRECT` route reaches the reflex and not the gate, and
that handing the same source back to the port makes the gate see it. Same device,
same wire, opposite decision, which is what makes the first result evidence rather
than the device merely not firing.

`ecall-reflex` measures the same property with an exception and no device in the
way; this one measures it through the interrupt controller. Both are worth having.

## What it exercises in the gate

This recipe is the only thing that drives `route`'s PLIC arm end to end, and it
depends on two gate properties that a purely exception-based reflex never
touches:

* **`peek`/`poke` use the access width the address and length imply.** QEMU's
  goldfish RTC accepts only 4-byte accesses, so a byte-at-a-time MMIO path cannot
  arm the one interrupting device on this machine.
* **`mie.MEIE` is enabled, so `route(vec, PORT)` can deliver a device source.**
  Without it the `IRQ_M_EXT` arm of the gate's trap handler is unreachable.

## What the operator has to do first

The reflex is deliberately incurious: it enumerates nothing, knows nothing about
device trees, and does not compute its own PLIC context. The mind reads `/soc/rtc@101000`
and `/soc/plic@c000000` out of the device tree, does the arithmetic, and pokes the
answers into `CONFIG` at entry+0x100:

| offset | field | filled by |
|---|---|---|
| +0x00 | PLIC claim/complete address for this hart's S-mode context | the mind |
| +0x08 | RTC base | the mind, from the device tree |
| +0x10 | period, nanoseconds | the mind |
| +0x18 | tick counter | the reflex |

`plic + 0x200000 + 0x1000*(2h + 1) + 4` is arithmetic that belongs in the mind, which
is what DESIGN.md §7's syscall row means by "the operator wires exactly that".

The mind also enables `IRQ_ENABLED` and sets the first alarm; the reflex re-arms
every subsequent one. `_rtc_idle` is the context it interrupts — it enables `sie.SEIE`
and `sstatus.SIE`, which is everything S-mode can enable, and cannot touch `mie`.

## What it clobbers

`t0`–`t6` and `a0`–`a1`, saving nothing. It is entered from `_rtc_idle`, installed by
the same operator, which keeps nothing across a `wfi`. A reflex interrupting code the
operator did not write would have to save and restore, and would be longer.

## Assurance: `tested`

It ran in the workshop and did what it was supposed to. Not proved, not isolated: a
bug here is a bug in S-mode code that the gate can still park and freeze, which is
the recoverability the gate actually guarantees.
