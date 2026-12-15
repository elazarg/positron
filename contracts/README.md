# What would count as correct?

Start with an outcome the owner cares about. Choose an observation that
could distinguish it from a plausible mistake. Decide how much uncertainty
the owner accepts and what the worker can change. This is optional operator
policy. The gate accepts programs without any of these files.

The [record service](../bench/oversight.py) and [DOS observer](../harness/worlds/dos/watch.py)
use the same [mission journal](../harness/contract.py). The examples
illustrate different answers to the same question.

| Contract | Sufficient evidence |
|---|---|
| [Detailed diagnostics](diagnostic.json) | Check every reply. Allow up to 50 ms for the p95 of each batch. |
| [Sampled service](sampled.json) | At least one correct sample per reported window. The measured timing covers every request. |
| [Interactive service](records.json) | Account for every reply and keep batch p95 at or below 1,500 µs. An ordered digest can do that. |
| [Descent](descent.json) | Witness a descent and check the cumulative count of reported faults on a separate PC. |

## Expressing an obligation

A contract has a preserved human `goal` and a nonempty map of named
`checks`. Each names allowed `sources`, a `scope` of `live` or `rehearsal`,
a `metric`, an `op` of `==`, `<=` or `>=`, a finite numeric target or
boolean equality target, and a `coverage` requirement.

* **every** needs adjacent intervals starting at 1 and a measurement that
  covers every opportunity in each interval. A known failure persists for
  the generation. Any missing coverage prevents later success from
  certifying the whole generation.
* **sample** assesses the latest window with evidence. A measurement can
  supersede a previous one. An unreadable window cannot erase a failure.
  Use a cumulative failure count if a later good sample must keep an earlier
  mistake visible.
* **witness** stays unknown until positive evidence exists, then retains
  the observation. This suits a particular event whose absence from a
  sampled view is inconclusive.

Optional `max_age_s` bounds freshness at query time. An expired positive
observation or one dated in the future becomes unknown. The local supervisor
timestamps reports on receipt. Adapters are responsible for acquisition
delay, ordering, clock quality and truthful coverage. A stored snapshot
describes its own `as_of` time. Reserve one interval numbering scheme per
check. Sources listed together must report compatible measurements.

A single failure makes the current assessment failed. All required checks
must be met and the action confirmed before the current generation is met.
Everything else is unknown. An unresolved observation can justify another
experiment. Missing evidence imposes no implicit rollback. The scope is
one generation. The journal retains retired outcomes, earlier predictions
and counterexamples. A new generation cannot rewrite a past miss.

## Control and recovery

The controller proposes a change with its worker epoch, current generation
and a prediction. The single supervisor serializes the effect.

1. `takeover()` retires outstanding worker authority. Read `view()` to
   recover the goal, measurements, counterexamples and any pending ticket.
2. `prepare(worker, generation, revision, prediction)` commits intent in
   local SQLite before an attempted change. A second proposal cannot replace it.
3. Inspect the actual service. Call `reconcile(ticket, actual, receipt)`
   with the observed identity. Reading back the prior identity records an
   unchanged operation. If an unexpected third implementation is confirmed,
   the supervisor can use `unexpected=True` to adopt that observation with
   an explicit divergence entry. When attribution is uncertain leave the
   ticket pending. Retrying an irreversible operation requires separate evidence.
4. The independent adapter calls `observe` with the confirmed generation,
   source, scope, interval, count, metrics and whether the method can cover
   all events. Stale or overlapping reports cannot certify the new generation.
   A new worker can continue from this evidence without inheriting the old
   worker's reasoning.

The journal contains local receipts. It cannot make a file write, device
command or controller process part of a SQLite transaction. The supervisor
must be trusted to read back the effect. A host with write access can change
the database. Long runs need a retention policy. The experiment keeps every
transition, with a snapshot per event, and records aggregate measurements
instead of one row per reply or pixel.

Inspect a live run without changing the journal.

```sh
python3 -m harness.contract run/check/mission.sqlite
python3 -m harness.contract run/check/mission.sqlite --history
```

For the interactive text channel a queued timeout raises `MindRefused` and
cancels dispatch. `MindPending` identifies an operation that started before
the timeout. Collect the result once with `port.reconcile(exc.ticket)`.
It can still be pending. The receipt lives in the current port process.
A dispatched multi-step command can itself fail partway through. Inspect
the world before deciding whether to retry.

See the [trial report](../bench/results/CONTINUITY.md) for commands,
measurements and limitations.
