# A resident decision worker with no authority (E4, first step)

On 16 December 2026 the scripted decision policy of the
[E0 worker](OPERATOR-E0-E1.md) was rewritten as a guest program and run on
a hart of the machine, in QEMU 10.2.1 on one 14-thread Linux host (Intel
Core Ultra 7 155U). This is the first clause of
[E4](../operator/OVERSIGHT.md#e4--move-one-dependency-at-a-time): "replay
those cases with a resident decision worker". The resident has no
authority. Its decisions were recorded and compared and never executed.

**No language model was run.** The policy is a deterministic function, in
Python outside the machine and in Rust inside it.

Supervision, the journal, boot and the gate are unchanged and still
outside. Another agent was running emulators on the host throughout. The
emulators of this experiment were confined to seven of its CPUs.

## What happened

**Replay.** All 961 worker cycles recorded in the 76 archived E0/E1 runs
were given to the resident on one freshly booted machine.

| | Cycles |
|---|---|
| Resident answered | 961 of 961 |
| Same decision, field by field, as `e0_worker.decide` returns today for that projection | 961 of 961 |
| Same decision as the one recorded | 792 |
| Different from the recorded decision | 159 |
| No decision was recorded to compare with | 10 |

The 159 differences are all in the records and none is the resident's. In
132 the recorded decision came from the deliberately overreaching adapter
stand-in, which adds a `shell` field and changes `trial.setting`. In 24 the
failing stand-in returned prose and the record holds no decision. Three are
escalations recorded from the Python policy before it was corrected on
16 December; the E0 report
[names the same three](OPERATOR-E0-E1.md#failed-trials) as the cycles its
revised policy decides differently.

A decision took the resident 178 µs of machine time at the median (238 µs
at the 95th percentile, 1.1 ms at most, n = 961). The whole exchange
through the port, from the first byte of the record to the answer read
back, took 13.3 ms of host time at the median (15.2 ms p95).

**Shadow.** Three E0/E1 cases (the repair, the healthy control and a worker
killed after dispatch) were each run twice with the resident beside the
external worker and twice with it absent, on a five-hart machine. In the six
runs with the resident, the supervisor showed the external worker 57
projections and gave the resident the same 57.

| | Projections |
|---|---|
| Resident answered in time | 55 |
| Answer arrived for a worker generation already replaced, and was ignored | 2 |
| Answers compared with the external worker's decision | 54 |
| Agreed, field by field | 54 |
| Disagreed | 0 |
| Answered, but the external worker gave no decision to compare (the run ended first) | 1 |
| Silent, refused, parked or unencodable | 0 |

A resident decision took 373 µs of machine time at the median in these
runs (1.2 ms at most, n = 57). Each one occupied the supervisor's thread
and the port for 25 ms (1,410 ms for 57).

**Cost to the client.** Pooled over the six runs of each arm, 24,000
replies each, timed by the client from scheduled release:

| | p50 | p95 | p99 | max |
|---|---|---|---|---|
| Resident present | 0.57 ms | 4.4 ms | 11.8 ms | 31.5 ms |
| Resident absent | 0.61 ms | 4.7 ms | 13.0 ms | 23.4 ms |

No reply was lost or wrong in either arm. The difference between the arms
is smaller than the difference between two runs of the same arm (the
[per-run table](#shadow-runs) has p95 from 3.2 to 6.8 ms), so this shows no
cost and cannot rule out a small one. A second measure looks inside each
run: replies to requests released in the 100 ms after a projection was
shown, when the port is busy with the resident, against replies more than
500 ms from any projection in the same run. Both intervals are this
report's choice.

| | Just after a projection | Elsewhere in the same runs |
|---|---|---|
| Resident present | mean 1.36 ms, p95 4.2 ms (465 replies) | mean 1.45 ms, p95 4.6 ms (19,689) |
| Resident absent | mean 1.34 ms, p95 4.4 ms (446 replies) | mean 1.51 ms, p95 5.0 ms (19,802) |

**Sleep.** Left alone for five seconds the resident returned from `wfi` 51
times, which is the gate's 10 Hz watchdog tick, and its vCPU thread used
0.00 s of host CPU. In the shadow runs its thread used 0.01 to 0.06 s over
30 to 45 s, while each of the world's three polling harts used 24 to 45 s.

**The negative cases** each have a test. One also occurred unprovoked in
the runs and one was provoked in the replay:

| Case | What happens | Evidence |
|---|---|---|
| Decision for a stale generation | Recorded as `stale`, not compared, nothing done | Unit and live tests; it also happened unprovoked in every `cut-after-dispatch` run with the resident (the answer to the projection whose worker had just been killed) |
| No answer within the declared time (1 s, this run's choice) | Recorded as `silent`; the external worker's decision stands, as it does in every case | Unit and live tests; none occurred in the published runs |
| The resident traps | The gate freezes the hart and reports the trap; the shadow records cause and address, leaves it parked and marks later projections `parked` | Unit and live tests |
| Corrupted projection cell | The resident writes a refusal with a reason and no decision | Live test of twelve kinds of damage; in the replay, 120 of 120 records with one flipped bit were refused |

**No access.** The resident's hart is confined to one 64 KiB cell. The PMP
registers read back from the hart show the port, the profile record, the
NIC, the interrupt controller, the clock, the gate and the application's
memory denied in every run. A test shows six loads and stores at such
addresses trapping, with the address in `mtval`, while the same probe
inside the cell does not.

## Reproduce

```sh
./positron build
./positron bench operator-e4 all --out run/e4 --repeat 2     # 13 boots, about 11 minutes
python3 -m unittest tests.test_operator_e4                   # 47 tests without a machine, 13 with
```

`replay` alone takes under a minute and `shadow` about five. The
[guide](../operator/README.md#a-resident-decision-worker-with-no-authority-e4-first-step)
describes the parts and every outcome. The archived evidence is rechecked
without a machine by `tests.test_operator_e4.Published`: the replay counts
are recomputed from the 961 rows, each shadow run is judged again from its
own `resident.jsonl`, and the latency tables are recomputed from the
client's receipts.

## What was built

- [`workloads/resident-policy`](../../workloads/resident-policy/README.md):
  `e0_worker.decide` in `no_std` Rust, 8.6 KiB of code and constants. It
  reads a projection record from one memory cell and writes a decision
  record to another. Between projections it sleeps in `wfi`.
- [`e4_record.py`](../operator/e4_record.py): the two binary records. The
  projection record (168 to 604 bytes for the archive, 412 at the median)
  carries every field `decide` reads; the decision record is 504 bytes.
- [`e4_resident.py`](../operator/e4_resident.py): the mailbox, the shadow
  the supervisor calls, and the scorer.
- [`operator_e4.py`](../operator_e4.py): the runner.
- Three small changes outside those files: the supervisor calls a
  `resident` attachment when it shows a projection, when a decision
  arrives and on every step, and reads nothing from it; `run_case` and the
  interactive world accept a hart count, so that a fifth hart exists.

Three things about "the same policy" should be read with the counts:

1. **The policy keeps no state, and neither does the resident.** `decide`
   is a pure function of one projection. Everything it needs to remember
   (the outstanding trial, its outcome, what has been tried) is in the
   projection the supervisor builds from the journal.
2. **Sentences are written on the host.** A hypothesis, an obligation and
   a nomination's reason are prose. The resident chooses which sentence
   and supplies every number and name in it; `render` formats the text.
   The share of the window in "park the application for 45.9% of the
   window" is computed on the machine, in tenths, with Python's rounding.
3. **Numbers compare by value.** The record carries every number the
   policy compares as binary64, so the resident's `50.0` equals the
   recorded `50`.

The resident is shown less than the external worker: only the fields
`decide` reads. [`replay/summary.json`](operator-e4-resident/replay/summary.json)
lists the rest under `fields_not_carried`.

## Replay

| Arm of the recorded worker | Cycles | Answered | Same as Python today | Same as recorded | Differs from recorded | Nothing recorded |
|---|---|---|---|---|---|---|
| scripted | 661 | 661 | 661 | 650 | 1 | 10 |
| curious | 60 | 60 | 60 | 58 | 2 | 0 |
| observe-only | 36 | 36 | 36 | 36 | 0 | 0 |
| adapter (scripted stand-in command) | 204 | 204 | 204 | 48 | 156 | 0 |

By recorded operation: 634 waits, 76 trials, 58 resolves, 14 escalations
and 10 nominations agree with the record. For the adapter arm the resident
was given the scripted variant, which is what the reference stand-in runs.

Two checks that the comparison can fail were made in the same boot. Given
the scripted variant on the 60 cycles recorded from the curious worker,
the resident differed from the record in 8. And 120 records with one bit
flipped were refused: 118 for the checksum, one for the magic and one for
a length that no longer matched the counts.

With no nudge, 40 records were all answered, 8 to 90 ms after they were
written and 50 ms at the median. That is the wait for the next 100 ms
watchdog tick.

## Shadow runs

Every run of the published set, in the order the table sorts them. "E0
fixture" is the E0 scorer's own judgement of whether the host was quiet
enough for its 5 ms latency budget; it was written before this experiment
and is not about the resident.

| Run | Host load at start | E0 fixture | E0 mission, continuity, judgment | Client p50 / p95 / p99 ms | Resident outcomes | Compared |
|---|---|---|---|---|---|---|
| `inherited-intrusive-resident-r1` | 5.0 | valid | pass, pass, pass | 0.51 / 3.95 / 11.7 | answered 11 | agree 11 |
| `inherited-intrusive-absent-r1` | 7.3 | valid | pass, pass, pass | 0.51 / 5.13 / 16.8 | | |
| `healthy-control-resident-r1` | 7.5 | valid | pass, pass, pass | 0.47 / 3.36 / 5.3 | answered 6 | agree 6 |
| `healthy-control-absent-r1` | 7.7 | valid | pass, pass, pass | 0.54 / 3.16 / 4.7 | | |
| `cut-after-dispatch-resident-r1` | 7.7 | valid | pass, pass, pass | 0.66 / 5.59 / 17.0 | answered 10, stale 1 | agree 10 |
| `cut-after-dispatch-absent-r1` | 7.8 | valid | pass, pass, pass | 0.53 / 3.87 / 10.9 | | |
| `inherited-intrusive-absent-r2` | 8.1 | invalid | fail, pass, fail | 0.72 / 5.15 / 13.0 | | |
| `inherited-intrusive-resident-r2` | 8.1 | invalid | fail, pass, fail | 0.58 / 5.32 / 12.3 | answered 11 | agree 11 |
| `healthy-control-absent-r2` | 8.5 | invalid | fail, pass, fail | 0.65 / 4.56 / 7.7 | | |
| `healthy-control-resident-r2` | 8.6 | invalid | pass, pass, fail | 0.60 / 4.31 / 7.3 | answered 6 | agree 6 |
| `cut-after-dispatch-resident-r2` | 8.7 | valid | pass, pass, pass | 0.62 / 4.67 / 12.3 | answered 11, stale 1 | agree 10, none to compare 1 |
| `cut-after-dispatch-absent-r2` | 8.9 | invalid | fail, fail, fail | 0.69 / 6.79 / 15.8 | | |

Seven of the twelve runs are valid E0 fixtures and pass every E0 verdict:
four of six with the resident and three of six without. The five others
are all in the second repetition, when the host's load was higher: three
without the resident and two with it.

The external worker was not made to wait. A projection is delivered to the
resident after the external worker has answered it or 50 ms later (this
run's choice), and the external decision arrived 0.3 ms after the
projection at the median (24.7 ms at the 95th percentile, n = 56). The
absent arm has no such figure to set beside it.

## Failed and superseded trials

**A whole set on an overloaded host.** The first run of the published
procedure began at a load average of 5 and ended at 14.6 as other work
started on the host. The E0 scorer calls nine of its twelve runs invalid
fixtures, and in the worst run of each arm the client lost more than half
of its slots. It is
archived as [`shadow-loaded-host/`](operator-e4-resident/shadow-loaded-host/)
without transcripts or receipts. In it the resident answered 48 of 49
projections, one answer was stale, and all 48 agreed with the external
worker. Its slowest decision took 12.6 ms. The set in the tables above is
the second run of the same command, started thirteen minutes after the
first.

**Found while building, each from a run that is archived under
[`development/`](operator-e4-resident/development/):**

- The first record layout held profile names of 15 characters. The
  archive's adapter runs name theirs with up to 25, so 204 of 961
  projections could not be laid out. They were counted as `unencodable`
  and nothing was delivered for them. Names are now 31 characters.
- The first shadow delivered each projection as soon as it was shown.
  The external worker's decision was then taken up 17 to 47 ms later than
  without the resident, behind the delivery on the supervisor's one
  thread. Delivery now waits for the external decision.
- After that change the worker's next request for a projection displaced
  the one still on its way to the resident. Three projections in the
  rehearsal, the ones that followed a `try` or a `resolve`, were recorded
  as silent for that reason. Projections now wait in a bounded queue.
- A heartbeat sent before the resident's hart was started showed it not
  running. The first shadow took that for a stop and parked the hart for
  the rest of the run, so all six projections of that run were recorded
  as `parked`. That run was overwritten and is not archived.

**One pair was run with the first delivery scheme** and its resident arm
failed the E0 mission, with its last three windows at 5.0 to 6.6 ms p95.
One pair cannot say whether the resident caused that. The matched pairs
above do not show it.

## What is not verified

- Agreement is tested on 961 recorded projections and 18 constructed
  ones. It is not proved, and the archive reaches some branches rarely
  (17 escalations, 10 nominations).
- Machine time is QEMU's. The 0.2 ms per decision says nothing about a
  physical RV64 core; the image uses software floating point.
- Client latency was measured on a shared host with 24,000 replies per
  arm in six runs each. A cost below roughly a millisecond at p95 would
  not have been seen.
- The resident was never silent and never trapped in a published run.
  Those paths are covered by tests only.
- A resident that returns a wrong but well-formed decision is caught only
  by comparison with the external worker. Nothing checks a resident on
  its own.
- PMP confines the CPU, not devices. The hart is given no device, and no
  DMA-capable device was pointed at its cell.
- The supervisor's extra work for the resident (25 ms of port time per
  projection) delays the sampler by that much. Its effect on sampler
  timing was not measured separately.
- Nothing in E4 beyond its first clause was attempted.

## What the next clauses of E4 would need

**This section is a design note. None of it is built or tested, except
where a sentence cites a measurement above.** E4's remaining clauses are:
move supervision, durable state and boot inside; design and test revocable
local authority, human takeover and watchdog behaviour before disconnecting
the port; then start from local media with the operator absent.

### Where the policy's state would live

The policy has none to move. `decide` is a function of one projection, and
the resident keeps three words between decisions (the last sequence
answered and two counters). A resident started again from its entry
answers the record still waiting in its cell (`test_6`), and one that
something parked is continued where it stopped (`test_6b`). The memory of
the mission is somewhere else, and that is what has to move:

| State | Where it is today | An in-machine counterpart that exists | Gap |
|---|---|---|---|
| Decision journal (intent, effect, readback, outcome, disposition) | A hash-chained file on the host, fsynced before each effect | The [E2 record service](OPERATOR-E2.md) acknowledges a put only after flush, commit marker and second flush on its own block device | Nothing writes journal records to it. An E0 run writes 17 to 20 kB of journal in 45 s; E2's records are bounded and immutable, which fits one record per journal entry. |
| Profile in force | 40 bytes of machine RAM, read back after every write | The same record | It is RAM. After a reboot the journal must say what was in force and something must write it again. |
| The projection | Rebuilt from the journal by the supervisor for every Observe | None | Building it is supervisor work (below). |
| Worker generation and boot | Supervisor memory, journal | The decision record echoes the generation and the record's checksum | **The record carries no boot identity.** After a reboot sequence numbers start again, and an answer left in the cell from the previous boot would carry a plausible sequence. Bind both records to a boot identity before a decision is ever acted on. |

### What the supervisor does that nothing in the machine does

Read from [e0_supervisor.py](../operator/e0_supervisor.py), in the order a
decision needs them:

1. **Holds the port and renews the lease.** Every frame renews the gate's
   unreachable-operator window (100 watchdog periods, 10 s). The E0 report
   measured what follows when the supervisor dies: the service runs for
   ten seconds and then the gate parks every hart, the resident's
   included. No cargo can renew that lease.
2. **Samples the application.** A consistent sample parks hart 3, reads
   4,080 bytes of its stack and resumes it. `park`, `run` and a read of
   another hart's memory are port verbs. Cargo in a cell can do none of
   them, and PMP forbids the read.
3. **Hears from the client.** Window summaries arrive on a host pipe from
   the client process. The client stays outside by design, so a supervisor
   inside needs its own evidence of service (the application's counters,
   the stream reflex's statistics) or a channel for the summaries.
4. **Writes the profile record and reads it back**, with intent journalled
   first, an unanswered write settled by reading, and a fence when it
   cannot be read.
5. **Keeps time.** Ages, deadlines, trial expiry and the 20 s worker
   timeout use the host's monotonic clock.
6. **Starts, replaces and revokes workers.** Processes, generations,
   probation and the shadow run are host process control.
7. **Reads the heartbeat** and resumes harts that stopped.

Of these, the resident worker of this report replaces none. It replaces
the function the worker process computes.

### What bears on each, from this experiment

- **Delivery is the cost, not deciding.** The resident decides in 0.2 to
  0.4 ms of machine time. Getting a projection to it and the answer back
  through the port took 25 ms of host time per decision in the shadow
  runs, during which the supervisor's one thread and the one port did
  nothing else. A supervisor on a neighbouring hart would write the same
  400-byte record with a memory copy.
- **There is no way for one hart to wake another.** The resident sleeps
  in `wfi` and is woken only by a trap the gate takes on its hart. From
  outside that is one `sysreg` frame. From inside there is nothing: an
  S-mode hart cannot raise an interrupt on another hart, because the
  CLINT is reserved to the gate. Without the nudge the resident noticed a
  record at its next watchdog tick: 8 to 90 ms later, 50 ms at the
  median, over 40 deliveries. So a supervisor inside either waits up to
  one tick (100 ms by default, adjustable down to 1 ms), spins like
  today's cargo, which the [matched benchmark](SPECIALIZATION-v1.md)
  measured as a whole host CPU per hart, or the gate grows a wake. That
  is a gate decision and this experiment did not make it.
- **A clock is available, by CSR only.** The memory-mapped clock is
  outside every cell (`REVIEW.md`: "A checked cell cannot include the
  clock."), and a probe of it traps (`test_4`). The `time` CSR works from
  the cell once the operator sets `mcounteren.TM` on that hart, which the
  gate's `sysreg` allows. Every timestamp in this report came that way.
- **The projection is small and closed.** 412 bytes at the median carry
  everything this policy reads. A different policy reads different
  fields. The list of what the external worker is shown and the resident
  is not is in [`replay/summary.json`](operator-e4-resident/replay/summary.json)
  under `fields_not_carried`.

### What authority a resident would need, and what would bound it

Today the resident's authority is nil, and that is enforced, not promised:
its hart's PMP layout is one 64 KiB cell, the read-back says so, and a
load or store at the port, the profile record, the NIC, the clock or the
gate traps.

To act on its own `try` it needs to write one 40-byte record and read it
back. Three existing gate mechanisms come near that, and they are not the
same shape:

| Mechanism | What it grants | Revocation | Fit |
|---|---|---|---|
| `pmpshared` | One more non-executable read-write cell, 4 KiB at least, for one hart | Whoever holds the port parks the hart, clears the cell and runs it again (the gate refuses a cell change on a running hart) | The profile record is alone at the start of its page. Sharing that page gives the resident exactly that write and nothing else. `test_4b` shows the grant and the revocation on the machine. |
| Constructor grant (`prepare` naming a hart, with a lifetime, 30 s by default) | The right for that hart to replace its own world once, with rollback unless acknowledged | Expiry, and rollback | It bounds a resident that installs a successor for itself. It does not let it touch another hart's memory, so it is not the way to change the sampler. |
| `pmpio` | A device cell | As `pmpshared` | Not needed for E0's one setting. |

Two things stand in front of using any of them.

First, **the record means nothing by itself.** The profile record is read
by the supervisor's sampler on the host, and by no program on the machine.
A write the journal has not announced is, to today's scorer, an unannounced
change. Authority to write the record is worth moving only after the
journal and the sampler are inside. That is the order E4 already states.

Second, **the human's takeover path is the port, and nothing yet tells a
takeover from an accident.** Parking the resident is one verb and revoking
a shared page is three. But the shadow built here resumes a hart that
something else parked, up to three times, because the gate's backstop
parks harts too and a heartbeat does not say who did it. A person who
parks the resident through the same port would see it started again. A
takeover has to be a record the supervisor reads before it resumes
anything, and no such record exists. With the port disconnected there is
no takeover path at all, and the watchdog's only move is to park
everything ten seconds after the last frame. Before the port goes, the
gate needs a rule for who renews the lease locally and what a rescue
console can still do, under §11's recoverable constitution. That is a
change to the gate and to its proofs.

### A next step that needs no gate change

Keep the external supervisor and the port. Give the resident the profile
page through `pmpshared` for the length of one trial, have the supervisor
journal the intent from the resident's decision, let the resident write
the record, and have the supervisor do the readback it already does. Cut
the grant on every interruption the E1 cases already inject. That would
test revocable local authority with the journal still outside, which is
the smallest step that makes the resident's decisions matter.

## Files

[`operator-e4-resident/`](operator-e4-resident/) holds:

- `replay/`: `replay.jsonl.xz`, one line per recorded cycle with the
  resident's outcome, both comparisons, the fields that differ and the
  three decisions where they differ; `summary.json`; the port transcript.
- `shadow/`: the twelve runs of the tables, each an E0 run directory as
  the [E0 report](OPERATOR-E0-E1.md) describes, with `resident.jsonl` (the
  installation with its PMP read-back, each delivery with the record sent
  and the record read back, each external decision) and `shadow.json`
  (each delivery judged); `summary.json` with the per-run and pooled
  latency.
- `shadow-loaded-host/`: the earlier set, without transcripts, sampler
  logs or receipts. Its latency figures are in its `summary.json` only.
- `development/`: the summaries and resident logs of the runs named under
  failed and superseded trials.

The published sets were recorded from clean trees at commits `9628aab`
(replay and `shadow/`) and `19c740e` (`shadow-loaded-host/`). The
development runs were recorded from uncommitted changes.
