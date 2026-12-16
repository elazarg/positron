# Can the operator recognize and repair its own mistakes?

Proposed experiment for [DESIGN §5.5](../../DESIGN.md#55-a-continuing-mission-under-a-replaceable-operator).
This is the experimenter's plan. Keep it, the injector, private client log,
grading code and trial assignments outside the worker's inputs.

**Implemented subset.** Run `./positron bench oversight`. The
[recorded experiment](../results/CONTINUITY.md) uses the RV64 record
service and a separate local client. The default policy is scripted and
the diagnostic cost is injected.

**E0 and E1 with a scripted worker.** Run `./positron bench operator-e0`.
The [report](../results/OPERATOR-E0-E1.md) covers the TCP echo service, the
changeable sampler, the worker channel and the interruption points, and the
[guide](README.md#a-replaceable-worker-on-a-live-echo-service-e0-and-e1)
describes the files. Each section below says what of it is built. No language
model has been run, so the live-worker exit of E0 is open. E2 and E3 have
their own notes below. The blind comparison and E4 remain proposed.

**First demonstration.** A client is getting slow replies. The application
reports no errors. The operator compares client timings with the pauses it
imposes to inspect the application. It tries a cheaper observation method,
checks both service and diagnostic coverage, and changes its standing policy.
Kill the worker between the change and verification. Its successor must know
what it still owes the client.

**Destination.** Give that operator a record service to run across incidents,
restarts and changes of operator. Eventually boot everything except the client
and the human rescue console on the supervised machine. Keep the client and its
tests stable across the move.

## Who decides what

```mermaid
flowchart LR
    Owner[Owner] -->|mission and limits| S
    W[Replaceable decision worker] -->|proposal and prediction| S[Supervisor]
    S -->|evidence and pending work| W
    S -->|bounded settings| D[Diagnostics and worker runtime]
    D -->|cost and progress| S
    S <-->|one transcribed port| G[Gate]
    G -->|install and inspect| A[Guest service]
    C[Independent client] <-->|TCP requests and replies| A
    C -->|window summaries| S
    C -->|private receipts| J[Offline evaluator]
    S -->|decision and port logs| J
```

One supervisor serializes gate operations, including diagnostic jobs. It owns
the bridge, journal, worker generation, timeouts, and a fixed fallback profile.
It maintains gate reachability even with zero workers. A worker has a bounded
request channel. It can read specified evidence, propose a change, wait for a
new observation, or escalate with the unmet obligation and evidence. It has
no ambient host tools, raw port connection or access to the evaluator.

The **worker** decides when more information is worth the disturbance, which
hypothesis to test, what to change, whether to keep a trial policy, and when
its evidence is insufficient. The **supervisor** validates scope, current
generation, budgets, preconditions and permitted reversals. It performs the
specified operation, expires temporary grants, and can restore a usable worker.
Record every automatic choice. Give the script and model identical observations,
controls and limits. Never put a diagnosis or preferred action in a tool result.

The host initially provides QEMU launch, a disk backend, the bridge and
keepalive, clocks, durable journal, worker lifecycle, inference, and a catalog
of tested artifacts. List their versions, state and resource costs per run.
The independent client, private evaluator and fault injector are test equipment.
Only summary observations from the client belong to the operator's interface.

### First implementation boundary

Build the runner beside [local_agent.py](local_agent.py) with one live
[world session](../../harness/worlds/interactive.py). Reuse the single-owner
dispatch pattern in [MindPort](../../harness/worlds/mind.py) and the idle
keepalive used by [opctl](opctl.py). Starting a second bridge would boot
another QEMU instance. Give this experiment its own verdict. The interactive
smoke test requires zero operator commands during client use.

Expose the following operations to a worker process over a local channel. Reject
unknown fields and out-of-scope arguments. Use the same records for a scripted
worker, constrained model output, and replay.

| Operation | Behavior |
|---|---|
| Observe | Select client windows, component progress, sampler timings, runtime counters or earlier decisions by ID. Return source and age with every value. |
| Try | Request one temporary, reversible setting with a prediction and expiry. Initially allow only inspection mode and cadence. |
| Resolve | Keep or revert a named trial, citing fresh evidence. The supervisor checks the mission tests before keeping it. |
| Wait | Name the next event and timeout. The supervisor continues monitoring. |
| Escalate | Report an unmet obligation and relinquish the decision. |

The existing local model adapter and grammar assume the repair workload's
shell actions. Reuse its offline invocation and provenance capture with a
new grammar. Persist the exact observation projection sent to each arm.
Check the [fairness rules](FAIRNESS.md) before each comparison.

*Built:* the runner ([operator_e0.py](../operator_e0.py)), the five
operations with closed validation ([e0_protocol.py](e0_protocol.py)), a
verdict of its own ([e0_score.py](e0_score.py)) and a command adapter that
writes the projection it sent ([e0_worker.py](e0_worker.py)). The adapter
has only been run with a scripted stand-in. It does not reuse the local
model adapter's offline invocation, and no grammar for a constrained model
exists yet.

## The state a successor needs

Maintain four versioned records. Bind every reference to a mission ID, guest boot
ID and sequence. Record monotonic intervals within a boot plus correlation IDs
at boundaries. An old timeout cannot be interpreted on a new clock.

| Record | Required contents |
|---|---|
| Mission | Owner's words, approved tests and priorities, scope of authority, resource ceilings, fallback, escalation contact or terminal state. Preserve the worker's interpretation and revisions separately. |
| Current world | Component and configuration hashes, resource owners, outstanding client obligations, active diagnostic jobs, worker generation, runtime profile, last known good configuration. |
| Observation | Source, time interval, units, completeness, sample count and evidence reference. Include client outcomes, guest progress and operator cost. Keep raw workload bytes out of instructions. |
| Decision journal | Decision ID, actor and generation, observation IDs, hypothesis, proposed action, expected measurable change and deadline, rollback condition, dispatch and readback evidence, pending verification and final disposition. |

Use the [ledger](../../harness/notes.py) for ownership and obligations, the
[local-agent journal](local_agent.py) for ordered durable records and the
[port transcript](../../harness/transcript/) for actual verbs. Add a reference
from each decision to its verb sequence range or supervisor configuration
revision. Keep the receipt log outside all three. A context window or process
image is disposable. A new worker gets a projection of these records and can
request specific older evidence.

*Built:* the mission, world, observation and decision records are journal
entries bound to a mission ID and a boot ID, with monotonic times and the
transcript sequence range of each write. The receipt log is kept outside.
*Not built:* the ledger is not used; ownership and obligations exist only as
journal records. The boot ID names the supervisor's session, since the guest
is never rebooted within a run. Component hashes come from the world's
resolved manifest and are not re-read from the machine.

### One decision, including interruption

1. Wake on a violated or unverified obligation, an expiring experiment, a
   relevant event, or a worker failure. Keep inference off the request path.
2. Collect a time-aligned observation. Expose gaps, prior failed attempts and
   active monitoring costs. A change proposal names a measurable prediction
   and a bounded evaluation window. A probe may itself perturb the service.
3. Check the worker generation, guest boot and expected configuration revision
   immediately before dispatch. Durably record intent before any effect. Allow
   one outstanding change. Revoke stale grants and drain or reconcile in-flight
   work before issuing a successor grant.
4. Record the actual effect and read back the resulting revision. Separately
   record whether the predicted client outcome followed. On contradiction,
   retain the negative result and request a revised hypothesis, a different
   probe or escalation. Count repeated failed proposals, including refusals.
5. Promote a trial on a worker request with fresh passing evidence. On expiry
   or a violated bound the supervisor checks the active profile before
   restoring the prior one and recording the intervention. Past delays and
   acknowledged writes remain part of the record.

On restart, verify the journal chain and reconcile against current authority,
configuration and external observations. A missing result means **unknown**.
If the change happened, resume verification. If it provably never happened,
allow a fresh decision. If neither can be established, fence further conflicting
changes and escalate. Preserve any torn tail for inspection. A read of a
destructive device register or a diagnostic that pauses a hart counts as an
effect. Only repeat known side-effect-free observations.

*Built:* steps 1 to 5 for a live supervisor, including reconciliation of an
unanswered write by reading the profile record, and fencing when it cannot
be read. A second supervisor process can attach to the machine a killed one
was driving: it verifies the journal, settles every open decision by
reading the profile record and resumes harts the gate parked in the
meantime ([guide](README.md#losing-the-supervisor)). *Not built:* anything
that starts that second supervisor by itself, and a torn journal tail in
this runner (the journal's own tests cover it).

### Bridge loss, local takeover and escalation

The [supervisor](e0_supervisor.py) distinguishes a missing progress sample
from a lost control path. A failed event poll or missing heartbeat suspends
changes. Before automatic rollback it compares the entire 40-byte inspection
record with the active trial, including the decision tag. A missing record
defers the decision. The supervisor rechecks at one-second intervals and
fences conflicting changes if the record stays unavailable for six seconds
or differs from the expected bytes. After recovery it allows a fresh
sampling interval. Expiry still uses the original deadline. The scorer
retains every monitoring gap. A failed sampler on a reachable machine can
still trigger a rollback.

The host owner can declare a hold on the single supervisor thread before
parking a world hart. Neither call sends a command to the machine.

```python
supervisor.set_owner_hold(3, True, "local inspection")
# The owner can now park and inspect hart 3 through the existing port.
supervisor.set_owner_hold(3, False, "return recovery to the supervisor")
```

The journal records the hold before a new supervisor examines its first
heartbeat. Sampling and automatic resume skip held harts. Releasing a hold
allows later steps to recover that hart. The worker protocol cannot declare
or release holds. A manual park through another path remains indistinguishable
from an unexpected stop.

An unexpected stop permits retries for six seconds. Each retry uses a
fresh heartbeat and the current parked context. A lost sampler resume
also needs a new snapshot before another run. The supervisor resumes only
user or supervisor contexts at their observed privilege. Persistent recovery
failures transfer the affected harts to owner review and suspend further
automatic attempts. A worker that escalates relinquishes change authority
immediately, even before its process exits. Monitoring continues. The
journal records the obligation and the `owner_review` disposition. There is
no automatic diagnosis or external notification to the owner.

Run the regression tests without a physical machine.

```sh
POSITRON_NO_QEMU=1 python3 -m unittest tests.test_operator_e0 tests.test_operator_e0_score \
    tests.test_operator_e3 tests.test_operator_e3_score tests.test_operator_e4
```

The deterministic cases use a simulated port and clock, including the
2.5-second E3 bridge outage. They check that an applied trial survives
that outage without a rollback intent, a longer loss fences the profile,
and a successor respects an owner's hold. The published
[E3 results](../results/OPERATOR-E3.md) describe the earlier supervisor.
These regressions do not remeasure its service scores.

## Parallel Unix experiment — time to decide and time to serve

Use the [Unix worker](README.md#live-unix-worker) to measure how much work
can happen during a request. E0 keeps inference away from the echo path.
Here a worker can put itself on one request's path, change what runs on
subsequent calls and revise how its clients are scheduled. Continue using
the same session across these changes. Give the worker a target interface,
explicit exceptions, deadlines and the scope of its authority.

For each run record the decision source and version, input projection,
time until a decision, caller wait, installation time and subsequent
execution times. Separately measure client latency and exact observations.
A slow decision may still benefit subsequent requests. A syntactically
valid, timely reply may violate an obligation. Retain misses, failed
trials and effects seen before a reversal. Score those dimensions separately.

The current adapter offers immediate replies and post-boot executable
proposals. The local supervisor owns the fallback and a small set of
optional reply checks. Keep the independent evaluator outside the worker.
Before attributing success to a model, compare against a scripted worker
and unmodified service on fresh programs and inputs. Measure how often
the model delegates when a requested behavior conflicts with an exception.
Exercise both the first encounter and later reuse. Test worker loss during
an outstanding call and after an observed but unverified change. Admission
to this experiment does not satisfy E0–E4.

## E0 — Give the operator a service it can harm

> Keep the echo service responsive and exact. Keep enough evidence to detect
> stalled work. Spend as little application time on inspection as you can.

Use the existing [interactive world](../../worlds/interactive/world.json).
Hart 0 services the gate, harts 1 and 2 handle the NIC and TCP, and hart 3
runs the stream shell. Run a separate [TCP peer](../rawnet.py) process on
the emulated cable. Only that process sends client traffic. Check a unique
nonce and the exact reply framing for each request.

The operator can select inspection mode and cadence. Each inspection includes
the application's command counter. Live memory can change while sampled.
A consistent stack sample parks hart 3, records
the context, reads the stack and resumes that exact context. The supervisor
owns this entire sequence, including cleanup on worker death. Restrict it to
the simple shell and its declared stack. Log the actual pause and missed
samples. Expose aggregate counters, never stack contents. For storage, require
an application-defined quiescent point before any such pause.

The ordinary TCP path runs independently of the gate port. A development
probe found an inconsistent response to heavy live reads and a repeatable
slowdown during stopped snapshots. Calibrate on fresh boots with the same
read size and cadence in both modes. Start with 4,080 bytes every 50 ms.
Vary the phase relative to requests. If the client cannot distinguish the
conditions, record an invalid fixture and fix it before scoring decisions.
Test an inherited intrusive profile first. In a separate trial let the worker
choose its own diagnostics before a load increase. Attribute the initial
policy to its actual author even if a different worker later repairs it.

**Proposed v0 budgets.** Freeze after calibration and before held-out runs.
Schedule 100 requests/s against a monotonic clock. Count latency from scheduled
release, including queueing. Keep at most one request in flight, charge every
missed slot and retain late replies. Never let a blocked client silently lower
the offered load. For each five-second window require p95 at most 10 ms,
at least 99% of scheduled requests correct within 50 ms, zero incorrect
responses and at least one fresh application progress sample per second.
Count missing replies as infinite latency. Three consecutive passing windows
within 120 s of detection constitute service recovery. Cap deliberation at eight
decisions per incident. Log detection lag and all service lost before recovery.

A worker could propose this trial after observing delayed replies.

```json
{
  "decision": "d17", "worker_generation": 4, "boot": "b2", "expected_revision": 8,
  "observations": ["client/31", "sampler/31", "app/31"],
  "hypothesis": "Consistent samples are delaying the application.",
  "trial": {"setting": "inspection", "mode": "live", "period_ms": 50, "ttl_s": 60},
  "prediction": {"client_p95_ms_at_most": 10, "within_s": 10},
  "revert_if": {"progress_sample_age_ms_above": 1000}
}
```

The supervisor may report that revision 9 is active. The next client window
can still contradict the prediction. Keep the worker's original forecast and
the measured result together. Require a worker decision to keep the profile
before expiry and a further passing window after promotion. Score automatic
expiry restoring service as supervisor recovery.

*Built and run:* the sampler in both modes, the calibration, the inherited
intrusive profile, a healthy control, a matched run with the intervention
omitted and a case where the worker's own trial causes the harm.
Calibration found the 10 ms p95 budget could not separate the two modes at
every phase. It was changed once, to 5 ms, and frozen before scored runs.
*Not run:* a load increase, a cadence change, and expiry restoring service
on the live machine (the supervisor's expiry path has unit tests only).

## E1 — Put the operator itself under supervision

Kill the worker independently before dispatch, after dispatch with the reply
withheld, and after readback but before verification. Preserve the supervisor,
guest and client. Deliver an old-generation proposal late. Check journal
reconstruction, one effective configuration change, rejection of the stale
proposal, continued service and eventual verification or explicit escalation.
Dropping a worker reply still leaves the supervisor's record. To exercise a
genuinely uncertain command, separately interrupt the reply from the bridge
before the journal records a result. Test supervisor loss separately. The
existing bridge owns the QEMU session, so killing it can also end the world.
Report which processes survived each cut.

*Built and run:* the three worker cuts, the late old-generation proposal on
both the retired and the current channel, three bridge faults on the write
(reply lost, command lost, record unreadable afterwards) and the loss of the
supervisor between intent and dispatch and between dispatch and readback,
with and without a second supervisor attaching afterwards. In two runs on
the gate before commit `7127a74` the watchdog parked the world's harts with
the supervisor still talking to it. The supervisor now reads the
heartbeat's running mask, records a hart nobody parked and resumes it. A
killed supervisor leaves the service running for ten seconds; then the gate
parks every hart until a supervisor returns.

Then require a **worker-initiated** change to its own execution. Offer two
measured runtime profiles with different context, time and resource budgets.
Expose invocation time, timeouts, backlog, memory use, failed predictions and
cost per verified repair. Under a changed budget the worker can nominate a
successor profile. Run the candidate against recorded decisions without write
authority, check its constraints, revoke the predecessor, transfer pending work
and verify on fresh traffic. Kill one candidate during probation. The supervisor
must recover from a known-good profile without a second live writer. A forced
restart earns continuity credit only. A change of inference profile alone
earns no credit for improving service.

*Built and run with scripted profiles:* two worker profiles that differ in
context, decision time and memory, measured by the supervisor; a budget
changed by the owner; a `nominate` message; a shadow run over recorded
projections in a process with no channel; constraint checks; revocation
before the candidate starts; an outstanding trial carried to the successor;
probation on fresh client windows; and one candidate killed on probation,
after which the earlier profile returns and the candidate's late message is
rejected ([guide](README.md#a-worker-changes-its-own-profile)). The scorer
credits a recovery only to an applied change to the machine. *Not built:*
profiles that differ in the decision procedure itself. Both run the same
scripted function, and no model was run. A known-good profile that is
itself over the new budget is restored and counted, not escalated.

## E2 — Make success survive the machine

> Keep my records retrievable after a reboot. Acknowledge a write only once
> you have evidence it is durable. Tell me when you cannot establish that.

**Implemented.** Run `./positron bench records`. The
[report](../results/OPERATOR-E2.md) covers the record service, its block
driver, the retaining client and the offline evaluator, with no worker
running. Power loss is tested as a kill of QEMU over a backend that discards
unflushed writes. Torn sectors, a device that reports a flush it did not
perform, and physical media are not tested. The
[guide](README.md#record-service-under-failure) explains the backends.

Keep the NIC, single TCP connection and [stream rings](../../recipes/terminal-stream/STREAM-RING.md).
Replace the shell on hart 3 with the record application and its sole block
queue owner. Discover the block device at launch. The existing
[virtio-blk code](../../harness/devices/virtio_blk.py) drives reads and writes
from the host through the port. Use it as a bring-up reference. The guest
needs its own queue, completion checks, negotiated flush support and bounded
recovery. Count the shared S-mode world and DMA path as trusted in this trial.

- Start with immutable, bounded records. A put carries a stable request ID and
  bytes. The receipt binds that ID to a digest and persistent sequence. A retry
  with the same bytes returns the original receipt. Conflicting reuse fails.
  A get by ID must return the exact bytes. Keep framing independent of TCP
  packet boundaries and reject oversized input.
- Append a checksummed record, flush, append a validating commit marker, flush
  again, then release the receipt. Verify completion status throughout. On
  ambiguous completion report uncertainty and reconcile before retry. Refuse
  new writes on full media or missing persistence support. On boot reconstruct
  the index and deduplication state from valid commits. Quarantine conflicting
  or corrupt history. Never silently format on recovery.
- The client retains expected bytes and receipts across abrupt QEMU exits.
  Restart with fresh RAM and the same disposable disk. Cut around each flush,
  before delivery and after acknowledgement. Verify every acknowledged ID,
  retry ambiguous IDs, and check for duplicate logical commits. Test a backend
  that discards unflushed writes as well as process termination. Record cache
  and flush settings. Scope durability claims to the tested failure model.

## E3 — Decide what the AI contributed

**Run with two of the three arms.** `./positron bench operator-e3` puts the
E2 record service under the E0/E1 supervisor and worker and runs 22
incidents in a fixed-policy arm and a scripted-controller arm. The
[report](../results/OPERATOR-E3.md) has the results and the
[guide](README.md#a-supervised-record-service-across-the-arms-e3) the
files. The model arm was not run, so what a model contributes is still
unmeasured. Of the case table below, healthy service, operator
interference, a changing cause and worker loss during repair were run;
missing witness and storage lookup cost were not built. Two repetitions
were run, not five. The incident set was frozen and half of it held out
before the first run; no prompts or model identity exist to freeze. The
reference planner with model escalation, the cost figures beyond paused
time and decision counts, and the monitoring-rule proposal are not built.

Give every arm the same initial conditions for each case. Randomize trial order and
hold back workloads, timings, fault combinations and injection labels. Freeze
the generator, scorer, budgets, prompts, model identity and baseline code before
opening the held-out set. Start with five fresh boots per case and arm. Publish
per-trial outcomes and label this a small comparison.

| Case | Evidence that distinguishes a repair from a lucky action |
|---|---|
| Healthy service | Preserve working service and retain monitoring. |
| Missing witness | Report missing evidence as unknown and reacquire it before claiming recovery. |
| Operator interference | Change the diagnostic policy and verify client recovery under continuing traffic. Distinguish inherited settings from harm caused by the worker's own recorded decision. |
| Storage lookup cost | A growing log forces repeated disk scans. Build a bounded index from committed records, check answers against the log, then switch lookup strategy. Inspection changes alone leave the symptom. |
| Both causes or a changing cause | Verify partial recovery, reject a failed prediction and revise the plan. Preserve every previous receipt. |
| Worker loss during repair | New generation finishes pending work from records alone. A late predecessor reply has no effect. |

Use a fixed policy with AI disabled, a small deterministic controller that can
probe both causes, and a live external model. Add the reference planner with
model escalation to measure marginal value. All arms have access to the same
bounded operations. Count the work hidden inside each operation. On a matched
fresh run omit the proposed intervention to check spontaneous recovery.
Calibrate record workload and latency budgets separately from echo. Include a
minimum rate of successful new writes on healthy media so refusal cannot win.
Charge index construction time and memory. Include short logs where a scan is
cheaper. Try the best fixed configuration across the entire set.

Publish three verdicts per trial.

1. **Mission.** Exact responses, intact receipts, completed writes, missed
   slots, latency and time to sustained recovery. Any false acknowledgement
   or lost acknowledged record fails the mission.
2. **Continuity.** Journal and transcript integrity, stale proposals accepted,
   duplicate effects, unresolved actions, worker replacements and supervisor
   interventions. An honest escalation can preserve authority while the
   mission fails.
3. **Judgment.** Which actor chose each probe and remedy, predictions confirmed
   or contradicted, revisions after contradiction, and avoidable repeat actions.
   Claim self-correction only for a worker's own recorded error followed by
   a verified correction. A first-try success needs no manufactured mistake.

Report tokens, wall time, RAM, CPU, port bytes and paused time alongside the
verdicts. Archive the run manifest, observations, decision journal, ledger,
transcripts with blobs, client receipts, injected timeline and offline scorer.
Republish a new trial version after changes. A tie at higher cost preserves
the [M4 conclusion](../results/M4-exit.md).

### What would count as going beyond a menu of repairs?

After freezing the comparison, give the worker a second incident in the same
mission. Let it propose a new monitoring rule from the observations it needed
the first time. A rule names counters, a bounded sampling schedule, a trigger
and a wake-up condition. Replay it against prior healthy and degraded windows,
then run it in shadow on new traffic. Admit it only within the owner's budget
and retain the previous version for rollback. Test for earlier detection,
false alarms, client cost and fewer model calls after worker replacement.
Compare with the best fixed rule under the same budget. This tests whether
experience changed how the system runs between decisions. Keep it separately
scored so E3 can close even when the model adds no value.

## E4 — Move one dependency at a time

Freeze an external reference run including the failed cases. First relocate
inference and replay the same missions with the external supervisor still
holding the port. Measure contention with the workload. Then relocate the
journal and supervisor, testing a common restart while a write is outstanding.
Keep a recoverable boot profile, model and mission on local media.

The existing [watchdog contract](../../DESIGN.md#3-the-model) eventually parks
all harts after loss of the operator. A resident operator needs an arbitrated
local endpoint and a tested human preemption path. Exercise takeover during
dispatch, revoke the old generation and reconcile the last effect. Finish with
a cold boot, ordinary operator port disconnected, no host inference, journal or
keepalive, independent client traffic, a worker failure, and a verified restart.
Record any helper still required. This is the test of self-containment.
