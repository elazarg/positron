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
devices. It proves that construction and final invocation can both live inside
the predecessor world. It does not yet prove that the staging cell was absent
from every predecessor ownership map; that requires the region handoff still
listed in PLAN.md M5.
