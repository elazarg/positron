# Formal mechanism models

This directory models the small machine-side mechanisms whose correctness is
part of Maxwell's claim. It does not prove that a successor workload is useful,
that a model chose well, or that QEMU implements RISC-V correctly.

The first target is the M5 transition engine:

- `Maxwell/Transition.lean` is an executable state machine for
  `prepare/activate/ack/finalize`, deadline rollback, and authoritative commits;
- `lake build` checks that every reachable state has one phase-consistent
  authoritative world, a provisional predecessor remains reserved, activation
  requires all four structural checks, failed generations and capabilities are
  not rewound, prepared candidates can be abandoned without consuming their
  numbers again, and any two accepted external commits receive strictly
  increasing sequences across arbitrary intervening steps, including rollback.

The model intentionally keeps `authority` as a separate state field instead of
deriving it from the phase. The preservation proof therefore checks that each
transition updates authority correctly rather than making the theorem true by
representation alone.

`nextCommit` is a semantic durability assumption in this model. The concrete
gate does not parse device records or allocate packet sequences. M5 must still
map this counter to state that cannot rewind with predecessor RAM, or
mechanically prevent provisional worlds from committing external effects. The
theorem proves the protocol obligation once that mapping exists; it is not
evidence that opaque cargo already obeys it.
