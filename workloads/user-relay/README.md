# user-relay — RV64 user context exchange

A supervisor reflex for QEMU RV64GC. Each hart executes one user context
until a delegated synchronous trap, then waits for another grant. The
operator supplies the address space and syscall semantics. The relay takes
its aligned, supervisor-only mailbox in a0. It requires the D extension.

Each little-endian mailbox starts with four 64-bit words (ownership, PC,
cause, satp), followed by x0–31, f0–31, fcsr and an aligned physical
range [start, end). On a fresh load or copy the relay writes each word
of that range back through the guest CPU before `fence.i`. This gives
QEMU a chance to invalidate translated code when a different image takes
over the same physical pages. Shared host writes alone bypass that step.
Ordinary resumes use an empty range. The operator publishes 1
to enter, the hart publishes 2 on a trap. The initial state is 0. Page
tables identity-map the relay and mailbox in supervisor mode. See the
[Unix world](../../worlds/unix/README.md) for limits and trust assumptions.
