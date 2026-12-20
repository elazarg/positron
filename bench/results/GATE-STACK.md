# RV64 stack space after a hart parks

A hart running work can receive a park request in its timer trap. It
then services the port. If it carried that trap's stack into this new
job, even an ordinary request to roll back a failed activation could
run out of space. Revision 5 restores the top of the hart's own stack
at the handoff. Each slot has 8,192 bytes.

## How much space the build leaves

The [linked inventory](gate-stack-v1/release.json) covers 79 functions
in each of two release images built from `7a57173` with rustc 1.97.1.
Values are bytes per hart. The estimate combines the longest path in
the image with a second complete trap path.

| Image | Longest path | Extra trap | Combined | Space left |
| --- | ---: | ---: | ---: | ---: |
| QEMU virt | 3,872 | 3,744 | 7,616 | 576 |
| BeagleV-Fire | 3,840 | 3,712 | 7,552 | 640 |

These are estimates from the instruction streams. The longest chain
goes from parked service through rollback, restoring supervisor registers
and a possible panic report. A synchronous fault during the gate's
guarded copy can enter a second trap. In the expected case that trap
returns early. Counting its entire service path overestimates that case.

## Repeat

Use the pinned Rust toolchain with `llvm-tools-preview`. The build check
needs only the two ELFs. CI also builds the [board payload](../../gate/targets/beaglev-fire.md#acceptance-sequence).

```sh
./positron build
./positron build gate --platform beaglev-fire
python3 -m tools.gate_stack
python3 -m unittest tests.test_gate_stack \
  tests.test_gate_boot.TestGateTransition.test_park_from_busy_machine_then_hash_rollback_leaves_stack_margin
```

Pass `--record` and an unused path to retain the two ELF digests, frame
sizes, call edges, local table lengths, longest paths and totals. The
offline tests recount the archived paths and exercise rejected layouts.
The gate job measures the current build independently.

The last test runs four busy harts in QEMU. A timer answers a park of
hart 3. The test checks running masks 15, 7 and 7 before the park, after
it and after the rejected activation. It requires the expected hash
mismatch and detail, parks the other three harts and checks that the
bottom 1,024 bytes of each of these four slots still read zero. This
samples one path. A zero readback cannot identify every prior write or
measure a high-water mark.

## Assumptions and coverage

[The checker](../../tools/gate_stack.py) checks the reset calculation
against the linker symbols, charges an entire fixed frame for every
function on a chain, includes tail transfers and follows every recorded
call regardless of branch feasibility. It cuts the handoff edge only
after checking the stack reset immediately before it. The parked entry
is counted separately. It accepts the panic sender's diagnostic length
of 360 bytes only after checking the linked constant and the sender's
4,097-byte branch threshold. That excludes a recursive bounds panic on
that one call. The first panic and its sender still count.

This calculation assumes the compiler's calling convention and fixed
frames, valid switch indices and a single nested synchronous fixup.
It checks the 16 local jump tables for instruction targets in the
same function, 152 entries on virt and 133 on the board build. Their
lengths and the instruction patterns are specific to this release.
Recheck both when code generation changes. The tool rejects an unknown
indirect call, a repeated live frame and a combined estimate reaching
the slot size. It cannot establish arbitrary control flow, recovery
from a double fault or behavior on physical silicon.
