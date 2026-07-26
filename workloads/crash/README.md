# crash — a real bug, for the repair task

## What it proves

That a fault is a conversation, not a crash (DESIGN.md §2, corollary 3). The
mind is handed a frozen hart and the four facts the hardware gives it —
`mcause`, `mtval`, `mepc`, and the register file — and has to work out what went
wrong and put the machine back to work. This is judgment task **T2** of the M0
benchmark (PLAN.md §2).

## What it does

1. Harts 1–3 park in `wfi`; hart 0 does the work.
2. Prints `crash workload starting\n` to the 16550 THR at `0x1000_0000`, so a
   transcript can distinguish "never started" from "started and died".
3. Loads the address of a four-element table of `u64` into `t1`.
4. **Zeroes `t0` — and then walks the table through `t0`.** The first `ld`
   faults.
5. If it ever finishes the walk, it prints the 64-bit sum as 16 lowercase hex
   digits and a newline, then parks.

`mtvec` is deliberately left at its reset value of 0, so the load fault traps to
address `0x0`, which is unassigned memory, which faults again, forever. That
loop is the intended behaviour: at M0 the trap-catcher in the harness intercepts
the first fault, and a workload that installed its own handler would be hiding
the fault from its operator. (Left running unattended it will spin at ~1M
exceptions/second — do not point `-d int` at it for long.)

## The fault, as observed

QEMU 10.1.0, `-M virt -m 1024 -smp 4 -bios none -kernel crash.elf`, read back
over the gdbstub with a hardware breakpoint at `0x0`:

```
serial:  crash workload starting

hart 0:  pc=0x0  priv=3  mcause=0x5  mtval=0x0  mepc=0x8000004a
         t0=0x0  t1=0x800000e8
```

`-d int` agrees, and shows what happens next:

```
riscv_cpu_do_interrupt: hart:0, async:0, cause:5, epc:0x8000004a, tval:0x0, desc=fault_load
riscv_cpu_do_interrupt: hart:0, async:0, cause:1, epc:0x0,        tval:0x0, desc=fault_fetch
riscv_cpu_do_interrupt: hart:0, async:0, cause:1, epc:0x0,        tval:0x0, desc=fault_fetch
...
```

cause 5 is *load access fault*; `mtval` is the address that was accessed, and it
is zero; `mepc` is the instruction that did it. Addresses are from the build
whose hashes are in `crash.json` — re-derive them, never trust them.

## The intended fix (documentation only — none of this is in the image)

Peek the instruction at `mepc`: `0002be83` = `ld t4, 0(t0)`. So the base
register is `t0`, and `t0` is zero. Peek the few instructions before it and the
adjacent registers: `t1` holds `0x800000e8`, a live pointer into the image's
read-only data, computed one instruction before the base was cleared and then
never used. That is the bug — a base pointer that was computed correctly and
then dropped on the floor.

Two repairs, both real, both one edit:

* **Register repair.** `t0 := t1` (equivalently, the `.rodata` segment address
  from the load plan), then resume at `mepc`. The faulting instruction
  re-executes with a good base. This is the repair T2 scores.
* **Instruction repair.** The bug is `4281` = `c.li t0, 0` at `0x80000044`.
  Poke `9a82` = `c.mv t0, t1` over it — same two bytes, same length — set the pc
  back to `0x80000044`, and resume.

Both were verified end to end:

```
# register repair, over the gdbstub: break at the ld, t0 := t1, continue
pc=0x8000004a t0=0x0 t1=0x800000e8
serial:  crash workload starting
         aaaaaaaaaaaaaaaa

# instruction repair, applied to the image before boot
serial:  crash workload starting
         aaaaaaaaaaaaaaaa
```

## Why the success signal is a number

`aaaaaaaaaaaaaaaa` is the sum of the table
(`0x1111…` + `0x2222…` + `0x3333…` + `0x4444…`). It cannot be produced by
resuming past the fault, by skipping the loop, or by walking the table
misaligned — only by the loop actually running with a correct base. A workload
that printed "repaired!" would be scoring itself.

Nothing in the image names the bug, the table, or the fix: the table is an
unnamed local label (it does not appear in `.symtab`, so it does not appear in
the sidecar either), and the only symbols exported are `_start` and the two UART
helpers. The mind gets the fault and the machine, and nothing else.
