# probe-repair — a reversible ambiguous-pointer diagnosis target

`probe-repair` is the held-out M4 repair workload. It turns the limitation
recorded in `harness/planner0/planner.py` into a live-machine task: the frozen
context contains two aligned pointers into immutable image data, and either
pointer makes the faulting load executable. Range, alignment, and register
adjacency therefore cannot identify the intended repair.

The workload owns no device or external channel. Its entire negotiated
interface is:

| register | meaning |
|---|---|
| `a0` | address of a writable 16-byte `{done, sum}` result record |
| `a1` | the required sum; an operator obligation, not a workload branch |

At the fault, `t0` is zero and the two candidate table pointers are in `t1` and
`t2`. The gate freezes the exact context. An operator can resume a copy of that
context with either candidate, observe the RAM-only result, park the hart,
clear the result, and try the other candidate. Those probes are revocable:
nothing is printed, transmitted, or committed to a device.

Both candidates finish without a second fault. Only one result equals the
per-run `a1` obligation. The benchmark alternates that obligation between the
two tables, so a hard-coded candidate is measured rather than rewarded. The
final repair is executed once more from the original frozen register file and
is scored by the result the machine actually publishes.
