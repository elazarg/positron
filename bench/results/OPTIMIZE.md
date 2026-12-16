# Learning during service

On 15 December 2026 one POSITRON machine served 1,536 requests over one
connection. Halfway through, the operator turned on online learning.
The independent client checked the returned sector, action and sequence
for every request. No reply was wrong or missing. Neither serving hart
was parked or relaunched between the service markers. The drive and rule
providers changed strategies as traffic changed.

## Recheck the evidence

Run from the repository root. Offline checks use the checked-in recordings.

```sh
./positron bench optimize --verify bench/results/dos-optimize
./positron bench optimize --verify bench/results/dos-optimize-paced
./positron bench discover --verify bench/results/dos-optimize-discover
./positron bench in-play --verify bench/results/dos-optimize-in-play
```

Fresh trials on Linux use the [operator guide](../../worlds/dos/OPTIMIZE.md).
This machine ran Ubuntu 26.04.1, Python 3.14.4 and QEMU 10.2.1 with four
RV64 harts. Recordings were made on top of `7e2a256` with the changes in
the working tree. The [driver sidecar](../../workloads/dos-drive/dos-drive.json)
identifies the resident binary. The classifier lab uses the same drive and
decision relay as DOS. The client and operator are external processes.
Only the two screen experiments need DOSBox-X.

```sh
./positron build gate dos-drive user-relay
./positron bench optimize --workdir run/new
./positron bench optimize --live --workdir run/paced
./positron bench discover --optimize --auto
./positron bench in-play --optimize --auto
```

## Continuous client

The [client](../optimize.py) first sends 768 calls to the existing direct
cache and fresh-execution path. It repeats the same block and threshold
sequence with learning enabled, including all setup and trial calls. The
clock input continues increasing. Reported times are client round trips in
microseconds. The 99th percentile uses the nearest rank.

| Workload | Calls per pass | Fixed mean | Adaptive mean | Fixed median | Adaptive median | Fixed p99 | Adaptive p99 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Two repeating keys | 256 | 869.1 | 123.1 | 782.7 | 29.0 | 1,681.9 | 1,163.4 |
| Changing thresholds | 256 | 780.8 | 149.3 | 774.3 | 54.6 | 1,059.4 | 1,032.6 |
| Two repeating keys again | 256 | 841.1 | 62.9 | 826.4 | 31.2 | 1,126.4 | 248.9 |
| Entire pass | 768 | 830.4 | 111.8 | 800.4 | 41.5 | 1,541.2 | 946.2 |

> **What this table supports (label added 2026-12-16).** One run: one
> machine, one connection, 768 fixed calls and then 768 adaptive calls. The
> fixed pass always ran first, so order and cold start are confounded with
> the treatment and there is no repeat to separate them. The recording was
> made from uncommitted changes on top of `7e2a256`. Its session header names
> only that commit and carries no dirty flag, so the code that produced it is
> identified by the commit that published it (`5f6d58b`), on trust. Of the
> 768 adaptive answers, 454 were reused from a memo of checked answers (206
> and 248 in the two phases that alternate **two keys**, none in the
> changing-threshold phase) and 314 were evaluated natively. Much of the gain
> in the two-key rows is therefore a cache hit on a two-entry workload.
> Recomputed from [`responses.jsonl`](dos-optimize/responses.jsonl) and the
> window notes in [`transcript.jsonl`](dos-optimize/transcript.jsonl): all 24
> timing cells, both longest gaps, the 314 and 454 totals and the per-phase
> reuse counts match.

The longest gap through a reply was 11.53 ms in the fixed pass and
1.27 ms in the adaptive pass. The first interval starts with the client.
The [response journal](dos-optimize/responses.jsonl) stores the ticket,
completion time from client start, duration in nanoseconds, action and
SHA-256 of the 512 returned bytes. The [machine transcript](dos-optimize/transcript.jsonl)
records drive samples and each eight-call window. The verifier checks
the sequence, results, counters, service interval and learner choices.
It reruns the learning algorithm on the recorded summaries. It cannot
independently reconstruct the operator's internal timing samples.

| Adaptive phase | Most-used drive policy | Drive hits | Most-used decision policy | Answers reused |
|---|---|---:|---|---:|
| Repeating | ready-folded, 25 of 32 windows | 220 | memo, 26 of 32 | 206 |
| Changing | ready-direct, 26 of 32 | 209 | spin, 26 of 32 | 0 |
| Return | ready-folded, 28 of 32 | 237 | memo, 31 of 32 | 248 |

The client deliberately alternates blocks 0 and 512, then cycles eight
blocks separated by 513. These patterns conflict in opposite placements.
The same classifier compares a reading with a threshold throughout. Only
the second phase changes the threshold on every call. The bandits see
completed calls, timings and key cardinality. They never receive this
schedule. The adaptive pass made 314 native evaluations and reused 454
checked answers. No external advisor joined this run.

## Paced client and external AI

The second client sleeps 10 ms after each completion. During service the
external coding assistant read live measurements and offered two new
strategies via the local worker. No separate model API was called.

```sh
python3 -m bench.operator.tune run/paced drive --offer '{"spin_us":12,"cache":8}'
python3 -m bench.operator.tune run/paced decisions --offer '{"spin_us":25,"cache":4}'
```

The [transcript](dos-optimize-paced/transcript.jsonl) shows admissions after
88 and 96 adaptive calls respectively. The decision proposal served 15 of
the 32 changing windows. The proposed drive placement was tried in four
windows. The learned preference for a longer guest idle budget mattered
more here. One changing phase saw just 80 drive hits, so the learner
still chose expensive placements under noisy timings.

| Paced client | Mean | Median | p99 | Longest gap including pacing |
|---|---:|---:|---:|---:|
| Fixed | 9.994 ms | 9.987 ms | 11.028 ms | 23.185 ms |
| Adaptive | 1.469 ms | 0.226 ms | 10.351 ms | 21.839 ms |

All [1,536 replies](dos-optimize-paced/responses.jsonl) passed. The longer
idle policy incurred 773,689,969 extra guest polling iterations before
reads. The upper tail still includes waits for interrupts. During development,
one request in a separate paced control pass took about a second. Its cause
remains unconfirmed. Treat continuity as ordered service on one connection
with measured gaps. No hard latency bound has been demonstrated.

## DOS checks

The automatic [discovery trial](dos-optimize-discover/interventions.jsonl)
observed PRISM miss and then return a serve, and DRIFT pass four gates.
Executable hashes stayed unchanged. The [in-play trial](dos-optimize-in-play/interventions.jsonl)
observed a floating sentry, a descent after repair, a descent at another
opening on relaunch and a paddle return. The screen checks are independent
of the rule interpreter. The counters below include native probes before
publication. Local calls before rule installation use neither path.

| Session | Launch | Interface calls | Native evaluations | Reused answers |
|---|---|---:|---:|---:|
| [Discovery](dos-optimize-discover/transcript.jsonl) | PRISM | 168 | 72 | 32 |
| Discovery | DRIFT | 90 | 77 | 14 |
| [In-play](dos-optimize-in-play/transcript.jsonl) | DEEP | 196 | 17 | 0 |
| In-play | DEEP again | 150 | 50 | 100 |
| In-play | PRISM | 98 | 87 | 12 |

## What the comparisons establish

The adaptive pass beat the original path on these two traffic patterns.
The fixed pass always ran first. Cold-start effects, host scheduling and
guest wake timing affect the comparison. The changes include avoiding a
redundant statistics request. A significant part of the gain comes from
making cheaper implementations available. The experiment leaves open how
much learning adds over the best single alternative selected in advance.
The measured speedups apply to the classifier service. The DOS evidence
establishes behavior during adaptation and says nothing about frame-rate
improvements. No result here requires rewriting the gate or arbitrary
applications, or moving inference onto the guest.
