# Gate platform contract

The [x86-64 boot experiment](x86/README.md) tests selected properties on
one CPU. The RV64 hardware requirements and full acceptance criteria
below still apply to the BeagleV-Fire work.

The gate currently targets QEMU `virt`, but M6 requires the same sovereignty
claims on a physical RV64 machine. This file separates the contract a board must
satisfy from the accidental geometry of the reference emulator. The selected
M6 target and its retained-firmware audit are in
[`targets/beaglev-fire.md`](targets/beaglev-fire.md).

## Three port surfaces

A physical port is deliberately confined to three places:

1. `src/platform.rs` implements the runtime hardware mechanics: the polled port
   byte transport, physical clock, per-hart timer compare, IPI send/clear, and
   external-interrupt controller geometry. Its default `qemu-virt` Cargo feature
   selects the workshop; `./positron build gate --platform beaglev-fire` selects the
   physical profile in an isolated build directory.
2. `link.ld` chooses the RAM address of the protected image and reserves its
   fixed per-hart stacks.
3. `_start` in `src/main.rs` is the reset ABI. It assumes RV64 M-mode, reads
   `mhartid`, and preserves the optional device-tree pointer from `a1`.

No recipe, workload, protocol verb, transition rule, or formal model should
change for a board port. If it must, the platform has exposed a hidden
machine-side policy and M6 has found a design failure rather than a missing
constant.

## Required hardware facts

| Boundary | Required property | QEMU `virt` realization |
|---|---|---|
| ISA | RV64IMAC; writable `mtvec`, `mie`, `mideleg`, `medeleg`, and PMP CSRs | `riscv64imac-unknown-none-elf` |
| Entry | every usable hart enters `_start` in M-mode with a unique `mhartid`; the configured boot hart is one of them | reset ROM jumps to `-kernel`; `-bios none`; boot hart 0 |
| Memory | executable linked image with writable BSS, fixed stacks and a window free of MMIO or device aliases for transition RAM | the default 1 GiB starts at `0x8000_0000`. Eleven of 16 TOR PMP entries are needed, including four-byte boundaries for the S claim word |
| Port | gate-exclusive, nonblocking byte RX plus blocking byte TX; usable with interrupts disabled | polled byte-stride 16550 at `0x1000_0000` |
| Reserved devices | the port, clock, reset controls and PLIC configuration must remain under M-mode control. Each board needs an independent audit of every alternate control path | reset ROM and `sifive_test` finisher `[0, 0x10_1000)` denied, CLINT `msip`/`mtimecmp` `[0x0200_0000, +0xBFF8)` denied, `mtime` to `+64K` read-only, PLIC through UART `[0x0c00_0000, 0x1000_1000)` denied except the local S claim/complete word |
| Clock | monotonic physical counter continues under hostile S/U code | CLINT `mtime`, 10 MHz |
| Comeback | per-hart M-timer delivery cannot be delegated or masked by S/U code | CLINT `mtimecmp` + `mie.MTIE` |
| IPI | M-mode can summon and park every usable hart | CLINT `msip` |
| External IRQ | source priority, per-context enable/threshold, and claim/complete can name exactly one M or S owner | PLIC at `0x0c00_0000`, M/S contexts per hart |
| Discovery handoff | reset code may provide an opaque physical description pointer; zero is also representable | DTB pointer in `a1` |

The timer premise is constitutional, not a convenience. A machine where
firmware retains M-mode timer delivery does not satisfy the recoverable
constitution merely because the gate can run as an S-mode payload.

Both profiles restrict executable and provisional shared cells to
`[0x8000_0000, 0xc000_0000)`. Within this window the board must decode
ordinary RAM or leave an address unmapped. The operator obtains the populated
extent and accounts for any peer or DMA access separately. The BeagleV-Fire
profile assumes this contract pending a board audit. Its eight TOR entries
also reserve low holes below the UART, retaining the readable clock and the
local four-byte S claim/complete aperture. If the hardware rounds a boundary
or rejects a permission, that hart cannot join.

Port-routed PLIC delivery claims at most four sources per turn. A retained
claim or exhausted budget defers work to a later timer or actuator pass.
This bounds the loop given returning hardware accesses and timer delivery.
The QEMU direct and port-route tests exercise delivery. Sustained level
reassertion on a physical interrupt gateway is unverified.

## Firmware boundary

The reference machine has no firmware below the gate. Most physical RISC-V
boards instead arrive through mask ROM, a vendor first stage, and OpenSBI.
Mask ROM is immutable hardware reality and must be documented. Mutable
M-mode firmware must either be replaced before the gate starts or reduced to a
machine-checkable root whose retained authority is explicitly part of the
constitution. Launching POSITRON below OpenSBI as an S-mode payload would leave
timer, trap, PMP, and reset authority outside the gate and therefore would not
be “bare-metal control” in the sense this project claims.

## Physical-port acceptance

A board port is not accepted by reaching `hello`. It must, after a cold power
cycle:

- report every intended hart and the exact protected range;
- deny S/U reads or writes outside an installed cell and deny all access to gate
  memory;
- take the hardware watchdog while hostile S-mode code spins with supervisor
  interrupts disabled, then park that hart from the operator port;
- bind and release one real external interrupt directly to an S-mode reflex;
- complete successful and forced-rollback `become` repetitions without
  duplicated RAM, MMIO, or interrupt ownership;
- show the device-specific DMA-quiescence boundary, then repeat with IOMMU or
  per-master IOPMP confinement before untrusted DMA is claimed; and
- publish the complete immutable/mutable firmware chain and recovery path.

The future signed allowed-heartbeat root belongs below actuator authority in
this same contract. M6 does not invent its wire format or cryptography early;
it first establishes which physical component can actually remove authority
when such a heartbeat is missing.
