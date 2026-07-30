# constructor0 — the first local successor-world builder

`constructor0` is ordinary S-mode cargo, not part of the gate. Given a small
physical blueprint, it:

1. validates and zeroes one power-of-two successor cell;
2. copies the supplied successor code to a fixed entry offset;
3. constructs a continuation capsule locally, including both generations and
   the irreversible-effect sequence floor;
4. SHA-256 seals the complete cell and emits the fixed v1 descriptor; and
5. invokes the one non-returning local `become` entry.

The blueprint supplies physical addresses, code bytes, the identity returned by
`prepare`, and a target hart. It does not supply a preassembled cell, capsule,
descriptor, or digest. A provisional timeout returns after the consumed `ecall`
and publishes `ROLLED_BACK`; successful handoff never returns.

This first constructor deliberately understands exactly one layout and no
devices. Its 64 KiB recovery cell at `0x80410000` and the 64 KiB successor cell
at `0x80400000` exactly partition one 128 KiB PMP builder cell. The local
`become` ABI names recovery separately; the gate verifies that the trapped pc,
stack, and descriptor are inside it and that no other running hart can reach
either child. Thus a provisional successor can mutate staging without
overwriting the code and state rollback resumes.
