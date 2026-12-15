# Can a running machine give its working memory away?

**Yes, for this streaming contract.** On an unpaged RISC-V machine in QEMU,
a new planner changed which writes could share storage. Four other layouts
defeated every possible write order in that model. A new consumer changed
the unit of work and released the same 16 KiB. Both changes were made while
the original machine was serving frames. Later machines used the results
without a live AI.

[Run the experiments](../../workloads/exchange/README.md) ·
[Controller](../exchange.py) · [Checks](../../tests/test_exchange.py)

## What had to remain true

Every input consists of 32 tiles of 64 independent 64-bit words. Each
output tile reads two source tiles chosen by a layout. The result of each
word must equal a rotation of the first input XOR the second input plus
the destination index, with the addition performed before the XOR. All
reads refer to the original frame. A frame can be overwritten as soon as
the producer hands it to the consumer. The producer checks all 2,048
words before counting the frame and releasing the next one.

The physical frame address, input sequence, requested layouts and output
values remain fixed through a change. The consumer, location of saved
values, number of active workers and evaluation order can change. No guest
page tables or gate changes were needed.

## First live run

Codex was the external operator. The operator wrote and built the
[planner](../../recipes/exchange-planner/src/main.rs) during the run after
inspecting the layouts and fallback counts. The two endpoints and a mailbox
for proposals existed at launch. The layout families were designed for this
experiment and their numbering was randomized. This was an open experiment,
with no independent party concealing the task.

| Observation | Verified frames | Layouts requiring a full snapshot |
|---|---:|---:|
| Initial observation | 621 | 4 of 6 |
| Immediately before installing the planner | 1,320,504 | 4 of 6 |
| First observation after installation | 1,322,062 | 2 of 6 |
| Next inspection | 1,490,264 | 0 of 6 |
| After changing the physical grants | 1,731,814 | 0 of 6 |
| Final readback | 1,901,978 | 0 of 6 |

The machine kept its previous service for the roughly 36 seconds before
installation. The 1,192-byte planner saw indices only. The consumer copied
each proposal into private memory, checked it, and derived the saves and
reads itself. The four snapshot counters stopped at 220,343 each. The
planner retired. Its CPU then wrote the released range from end to end
887,488 times. An attempted store by the former owner faulted at the
revoked address. The port recorded about 58 ms between parking the consumer
and resuming it, including the deliberate fault probe.

In-place execution reduces peak scratch capacity. It still does work.
The six schedules saved 0, 1, 1, 31, 0 and 24 tiles per frame respectively.
The fourth layout reused the same two scratch tiles 31 times.
[Live history](exchange-v0/live/history.json),
[final counters](exchange-v0/live/final.json) and
[gate transcript](exchange-v0/live/machine/transcript.jsonl).

## A failure that required changing the implementation

In the [second run](exchange-v0/replacement/history.json), every input
was read twice at independently shuffled destinations. The planner found
no solution. For each possible set of already completed outputs we counted
how many overwritten originals still had unread users. A set over budget
cannot extend a legal prefix. Enumerating all remaining sets exhausted the
four searches at prefix lengths 6, 5, 6 and 6. Each is an impossibility
result for this particular whole-tile executor with two slots, assuming
each output is written once and saved originals occupy whole slots.

The operator wrote a [448-byte replacement](../../recipes/exchange-lanes/src/main.rs)
during service. It visits one word position across all 32 tiles, snapshots
that column in **256 bytes**, computes the corresponding outputs, then
moves to the next column. All 64 columns are independent under this contract.
The new implementation therefore handles any allowed pair of sources for
each tile. It needs no search.

- An intentionally faulty candidate acknowledged the first shadow frame
  without producing its output. The controller rejected it. The original
  consumer kept working. The [regression test](../../tests/test_exchange.py)
  reproduces the false acknowledgement.
- A fresh candidate processed independent random bytes in separate physical
  memory. Its grants excluded the live stream. During preparation and
  qualification the incumbent advanced from 1,841,936 to 1,905,568 frames.
- The controller drained at frame 1,906,682, revoked the old consumer's
  stream access and tested a stale write. It gave that CPU a new job using
  the former snapshot region. The producer resumed with the new consumer.
  The port recorded about 68 ms from producer park to resume, including
  the fault probe. These are host command intervals. They exclude time
  spent waiting for the frame boundary.
- The [final readback](exchange-v0/replacement/final.json) counted 1,910,216
  verified frames including 3,534 processed by the replacement. The
  original consumer's counters froze at the handoff. The first live CLI
  kept displaying those counters as the active mode. It now shows the
  replacement count separately.

[Inputs](exchange-v0/replacement/input.json) and
[gate transcript](exchange-v0/replacement/machine/transcript.jsonl).

## A cost the output checks missed

The first replacement put code and stack on one 4 KiB page. Throughput fell
sharply. The [automatic repeat](exchange-v0/adapt/verdict.json) let the
controller compare two stack positions in the same 8 KiB private region.
It restarted the same native entry at frame boundaries, changing only the
stack pointer between placements. A memory tenant ran throughout. Each
placement had three roughly 150 ms observation windows.

| Stack placement | Median verified frames per second |
|---|---:|
| Same page as code | 767 |
| Following page | 25,033 |

The controller kept the second placement. The 32.7× ratio compares two
placements of the replacement under QEMU on this host. It establishes
neither a speedup over the original consumer nor a hardware result. The
underlying emulator cost has not been isolated. The new default trades
one additional 4 KiB page of private capacity for the observed benefit.
The 256-byte figure covers only the input snapshot. The program also
needs code, a stack and a shared control page.

## What can run without live AI

| Run | What happened |
|---|---|
| [Exclusive](exchange-v0/controls/exclusive/verdict.json) | The producer lost access to the shared region before the consumer received it. The old pointer faulted. The consumer then lost access and the producer verified the returned frame. |
| [Rejection](exchange-v0/controls/rejection/verdict.json) | Duplicate and out-of-range indices were refused. A planner store to the frame faulted. Service continued and a fresh planner succeeded. |
| [Unattended](exchange-v0/controls/unattended/verdict.json) | A planner provisioned at boot solved a new catalog. The guest verified 2,048 frames without an intervening port command. |
| [Cached](exchange-v0/controls/cached/verdict.json) | The reversed catalog used the previous schedules on a new data seed. The guest checked the proposals again. No planner ran, no snapshot region was granted, and 2,048 frames completed without a command. |
| [Automatic](exchange-v0/automatic/verdict.json) | A deterministic host controller observed snapshot use, installed the planner and reclaimed the memory. Both jobs progressed over a quiet interval. |
| [Automatic replacement](exchange-v0/adapt/verdict.json) | The deterministic host escalated from unsuccessful search to isolated trials, replacement and stack comparison. The run ended at 106,569 verified frames. |
| [Transfer](exchange-v0/transfer/verdict.json) | A fresh machine started the known replacement directly on four unseen layouts and verified 2,048 frames. No planner, original consumer, snapshot grant or intervening port command was needed. |

The controller uses a bounded wait for proposals. A timeout alone says
nothing about whether a legal schedule exists. The separate prefix check
returns no conclusion on search cutoff.

## Scope of the evidence

The gate enforces physical access boundaries between CPUs. In the continuous
stream the two trusted endpoints cooperate through release/acquire handoffs.
Only the exclusive control revokes access at every transfer. The planner's
suggestions are checked before use. A replacement endpoint becomes trusted
after testing. It can write the granted control page, and a finite shadow
trial cannot prove future correctness. The host orchestrates installation
and remains part of the gate's liveness contract. There is no resident LLM.

The generator and verifier share a pure operation. Each recorded run also
ends with an independent Python comparison of the final physical frame.
Tests validate the nine transcripts, recover those bytes, check the
recorded output hashes and recompute schedule costs. The measurements
cover this declared frame interface. They do not show automatic discovery
of arbitrary pointer lifetimes, safe rewriting of opaque binaries, a
reduction in total machine RAM, or elimination of paging in the Unix world.
