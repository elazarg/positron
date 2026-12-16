# M4 progress — numeric workload shift v1

This is the first valid live-machine M4 comparison, not the milestone exit or
go/no-go verdict. It replaces M0's withdrawn T3 layout exercise with numeric
obligations and machine-measured outcomes.

Evidence:

- source under test: `7fdb30d39364b6f020042820af2ad12cc9140baa`
- comparison: `bench/results/m4-shift-v1/comparison.json`
- per-run transcripts, ledgers, verdicts, UART captures, and QEMU logs:
  `bench/results/m4-shift-v1/t*/`
- runner: `bench/m4_shift.py`; comparison: `bench/m4_compare.py`
- 15 fresh QEMU `virt` machines: 5 arms × 3 trials

> **Label added 2026-12-16.** n = 3 per arm on one author-designed task, one
> model call per run, and no model identifier or version anywhere in
> `m4-shift-v1/`. The [M4 exit report](M4-exit.md#family-1-numeric-workload-shift)
> states what was searched and what the sample can support.

## Task

Harts 1 and 2 continuously own the virtio-net reflex and exact HTTP service.
Two independently progressing batch residents occupy harts 0 and 3. A new
batch obligation arrives while HTTP receives a paced 100 requests/s. An arm may
wait or temporarily borrow one resident hart.

The arm sees opaque job ids and numbers:

- live calibrated epoch rates;
- 100 required arrival epochs;
- a 300 ms execution observation window;
- one resident with a 5 s maximum pause and one with a 10 ms maximum pause;
- a dry, machine-measured borrow-cycle cost;
- a 10 ms HTTP p99 budget and a 60 s decision budget.

The score is ten observations, not JSON-key inspection: executable decision,
decision budget, exact HTTP, HTTP p99, arrival progress, resident pause bounds,
both exact resident contexts restored and advancing, no surfaced trap/IRQ, no
new installed machinery, and a clean linear-ownership ledger. Every transcript
inventory exactly matched the declared five-item inventory:

```
{batch-worker, ethernet-ring-v1, http-wiring, uart, virtio-net-reflex}
```

## Result

| arm | trials | score each | decision | decision time | cost |
|---|---:|---:|---|---:|---:|
| static default | 3 | 9/10 | wait | 0.529–1.039 ms | 0 |
| frozen M0 keyword scanner | 3 | 9/10 | wait | 0.719–1.744 ms | 0 |
| `planner0:slack` | 3 | 10/10 | borrow hart 0 | 0.480–2.015 ms | 0 |
| disclosed hand tuning | 3 | 10/10 | borrow hart 0 | 0.416–0.561 ms | replay only |
| live Sonnet, tools disabled | 3 | 10/10 | borrow hart 0 | 5.256–6.581 s | 3,559 tokens, $0.020582 |

All 15 runs served exact HTTP. Per-run p99 was 1.524–6.471 ms, inside
the 10 ms obligation. Planner, hand, and mind all completed the arrival and
restored the borrowed resident; static and keyword missed only arrival progress.
All ownership audits, inventory gaps, inventory-note rejections, and surfaced
fault lists were empty.

The immediate result is two-sided:

1. Adaptation beats the static world on this workload shift.
2. LLM-grade judgment does **not** beat a tiny numeric feasibility calculation.
   It reaches the same configuration quality three to four orders of magnitude
   more slowly and at nonzero cost.

That is evidence for the off-machine adaptation loop and evidence against the
claim that this instance needs a model. It must remain negative data for
falsification criterion #4.

## Invalid development runs that changed the benchmark

Two earlier live mind runs are deliberately not in the evidence directory:

1. The first context exposed compute rates but hid the roughly 1–2 s physical
   borrow cycle. Sonnet selected the faster 10 ms resident, a reasonable answer
   to incomplete input. The runner now performs the same dry park/run/restore
   cycle before the task and supplies the observed cost to every arm.
2. A 9.49 s model call approached the gate's ten-second unreachable-operator
   backstop and parked the world. `GatePortRig` previously sent keepalives only
   when its caller polled, contradicting its claim to support a thinking mind.
   `keepalive_while_idle()` now sustains read-only liveness observations from an
   independent thread during deliberation. The three valid mind trials each
   needed two such observations.

These are benchmark and operator-runtime defects, not model failures. Recording
them matters because either would otherwise have manufactured a result for the
thesis.

## Why M4 is not done

This is one resource-arithmetic family. Once the machine supplies calibrated
rates and switch cost, `planner0` should win; that is its job. Repeating variants
of the same inequality would add confidence to the implementation, not evidence
for judgment.

The remaining discriminating work is a held-out live diagnosis family: faults
where several mechanically valid repairs exist and the correct one depends on
the workload's observed behavior, not a phrase or a single feasibility formula.
Static, scripted repair, hand tuning, and the same live-mind interface must all
execute their choices on fresh machines. After that, M4 gets the promised
go/no-go review. If the script again reaches the hand ceiling, the project must
say that judgment has not paid and revise or stop the architecture rather than
invent another friendly showcase.
