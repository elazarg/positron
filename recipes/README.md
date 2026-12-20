# recipes/ — the operator's corpus

> "The operator carries a corpus of known-good components — drivers, ring buffers, TCP, a wasm
> sandbox, a page-table builder, a work-stealing scheduler for when one is warranted — as source plus
> prebuilt blobs. This library is the operator's *education*, versioned with the mind, not shipped in
> the machine. Nothing in it is privileged; nothing in it is mandatory; every installation is a
> logged choice." — DESIGN.md §5.2

Nothing here is part of the platform. A POSITRON machine with zero recipes installed is valid
(anti-requirement §9.7) — and useless, like a lathe without a machinist. Everything in this
directory exists because some operator decided some machine needed it, and can be removed by
deciding otherwise.

## What a recipe is

An ordinary Rust crate, plus a note saying what it costs and what it is worth trusting:

```
recipes/<name>/
  Cargo.toml  .cargo/config.toml  link.ld   ordinary crate, no dependencies, no runtime
  src/main.rs                               the reflex itself
  README.md                                 what it proves, what it clobbers, how far to trust it
  <name>.json                               sidecar: load addr, entry, symbols, sha256
```

`python3 tools/build.py <name>` produces `build/recipes/<name>.{elf,bin}` and the sidecar. The
sidecar is the operator's *cargo manifest*, not a kernel format: the mind reads it to know where to
poke and what to enter, and the machine never sees it.

The [operator's load checks](../workloads/README.md#what-the-operator-checks-at-load-time)
compare a built recipe with its manifest and check co-resident physical
segments for overlap before staging them.

Every recipe's README must state its **assurance level** in the vocabulary of §5.3 — `proved`,
`isolated`, `guarded`, `tested`, or `judgment` — because `Ledger.audit()` goes red on a `proved`
with no evidence, and that is DESIGN.md §13.7 ("assurance dishonesty") made into a test that can
fail.

## What is here

| recipe | binds | what it proves | assurance |
|---|---|---|---|
| `ecall-reflex` | exception 9 (`ecall` from S-mode) | a reflex on the metal with the gate off the path; a *syscall* as an operator's installation rather than a platform facility | `tested` |
| `rtc-tick` | PLIC source 11 (goldfish RTC) | the same property through a real **device** interrupt: RTC → PLIC → `mideleg` → `stvec` → reflex, with the gate executing nothing per interrupt | `tested` |
| `virtio-net` | a discovered virtio NIC's PLIC source | sole device ownership behind bounded Ethernet RX/TX rings; policy runs as a separate workload with both mind and gate off the per-packet path | `tested` |
| `terminal-stream` | Ethernet rings plus two application byte rings | TCP is replaceable world cargo: a transport-independent application gets bounded input/output without inheriting a socket or device ABI | `tested` |
| `media-sink` | the `media` frame and audio rings | the video/audio ownership edge without a display: headers validated, complete frames acknowledged, PCM drained, and a real presentation reflex can replace it at the same address | `tested` |

## The UART echo reflex, and why it is not here

PLAN.md M1 asks for a "UART echo reflex". It is not in this directory, and the reason belongs in the
corpus rather than in a silent substitution.

**QEMU `virt` has exactly one 16550, and the gate's port is that UART** (DESIGN.md §4: "Port
transport: the 16550 UART (~50 lines) for bring-up"). A reflex bound to UART0's interrupt would drain
the receive FIFO the gate is polling for the operator's own frames. The operator would install the
reflex and immediately lose the ability to say anything else — including "stop".

There are four ways out:

1. **Give the reflex a different device.** `virt` also has a `google,goldfish-rtc` at `0x101000` on
   PLIC source 11 — a genuine interrupting device. **This is `recipes/rtc-tick`, and it is the
   one to read if you want the device path**: 99 interrupts serviced in 2.0 s at a 20 ms period, with
   zero `irq` events and zero traps reaching the gate.
2. **Put the port on a second UART.** `virt` accepts `-device pci-serial` on its PCIe bus, and the
   *mind* could enumerate ECAM at `0x30000000`, program the BAR, and read the bridge's
   `interrupt-map` to learn which PLIC line INTA lands on — all in its own head, with the gate
   learning nothing about PCI. This is the most interesting option and the most work; it is a good
   M2 task, when a virtio-net reflex needs the same PCI machinery anyway.
3. **Put the port on virtio-console.** DESIGN.md §4 explicitly allows this ("virtio-console when
   bandwidth matters"), but a virtio-mmio driver is 200+ lines in the *gate*, spent on a demo rather
   than on a need.
4. **Bind an exception instead of a device interrupt.** What `ecall-reflex` does. It removes the
   device from the question entirely and isolates the property under test: after
   `route(16+9, DIRECT(pc, S))` the gate has set one `medeleg` bit and written `stvec`, and every
   subsequent event goes CPU → `stvec` → reflex → `sret` with no gate code executing.

(4) was chosen because it measures the actual claim more cleanly than an echo would. An echo's rate
is bounded by the serial line, so "the gate is not on the path" would have been inferred rather than
observed. `ecall-reflex` runs at 3.2–3.5 M events/s, and the gate's contribution is
~3×10⁻⁶ frames per event — and those frames are watchdog heartbeats, not involvement.

The honest summary: **the property M1 asked about is demonstrated and measured through both an
exception (`ecall-reflex`) and a real device interrupt (`rtc-tick`).** The specific *peripheral* named
in the milestone text — the 16550 — is not it, for the platform reason above, and option (2)
is how that would get done.

`rtc-tick` also carries the corpus's only end-to-end exercise of `route`'s PLIC arm, which depends on
two gate properties nothing else reaches: MMIO at the width the address and length imply (the RTC's
control registers accept only 4-byte accesses), and `mie.MEIE` enabled so a device source routed to
the port can actually be delivered.

## Assurance, stated plainly

Every reflex in this corpus today is `tested`, not `proved`. They were run in the workshop and they
did what they were supposed to. Mind-written interrupt handlers will have bugs (DESIGN.md §16), and
the honest description of this corpus is "tested and sovereign-recoverable, not verified" — with the
recoverability being the part the gate actually guarantees: a reflex that faults freezes its context
and becomes a conversation, and a reflex that spins forever is parked by a watchdog it cannot mask.
