# hello — the first thing the operator ever ran

## What it proves

That the control loop closes: the mind can put bytes into a machine's RAM
(`poke`), start a hart on them (`run`), and see the consequence in the world.
It is the M0 exit criterion (PLAN.md §2) reduced to its smallest honest form —
if this line does not appear, nothing else in the project means anything.

## What it does

1. Every hart arrives at `_start` and reads `mhartid`.
2. Harts 1–3 park in `wfi` forever. A workload uses the harts it was given and
   no others; parking also makes the UART single-writer without a lock.
3. Hart 0 zeroes `.bss` (nothing ran a loader for it), then writes
   `hello from positron workload\n` byte by byte to the 16550 THR at
   `0x1000_0000`, polling LSR bit 5 (THRE) before each byte.
4. Hart 0 parks in `wfi`. The workload never exits, because there is nothing to
   exit to — the operator decides what happens next.

## Expected output

Exactly 28 bytes, once:

```
hello from positron workload
```

Observed (QEMU 10.1.0, `-M virt -m 1024 -smp 4 -bios none -kernel hello.elf`):

```
0000000   h   e   l   l   o       f   r   o   m       m   a   x   w   e
0000020   l   l       w   o   r   k   l   o   a   d  \n
0000034
```

QEMU was still running when the test's timeout killed it — the parked harts are
the machine waiting for its operator, which is the correct end state.

## Entry state it assumes

M-mode, MMU off, `mtvec` untouched (it never traps), interrupts never enabled.
It ignores `a0`/`a1`: QEMU's reset ROM leaves hartid and a DTB pointer there,
but at M1 the *gate* starts this image and promises nothing about registers, so
depending on them would be depending on the boot ROM.

## Loading it

`build/workloads/hello.bin` is the flat image; `hello.json` says where it goes.
`load_addr == entry == _start == 0x8000_0000` by construction (see `link.ld`):
the mind pokes the blob at `load_addr` and runs hart 0 at `entry`. The stack
lives past the end of the image and is not part of the blob, so poking 140 bytes
is enough — but the 16 KiB behind it must be RAM the operator has not given to
anyone else.
