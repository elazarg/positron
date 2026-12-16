# Formal mechanism models

This directory models the small machine-side mechanisms whose correctness is
part of POSITRON's claim. It does not prove that a successor workload is useful,
that a model chose well, or that QEMU implements RISC-V correctly.

The M5 transition engine and its recoverable constitution have two models.

- `Positron/Transition.lean` is an executable state machine for
  `prepare/activate/ack/finalize`, deadline rollback, and authoritative commits.
  Each step names who invokes it: the operator port, or one hart through an
  `ecall`. `prepare` may name the single constructor hart allowed to invoke the
  local become; with no name the identity is usable only by the operator's
  remote `activate`.
- `lake build` checks that every reachable state has one phase-consistent
  authoritative world, a provisional predecessor remains reserved, activation
  requires every structural check in `Candidate.valid`, failed generations and capabilities are
  not rewound, prepared candidates can be abandoned without consuming their
  numbers again, provisional worlds have no external-effect authority, and any
  two accepted external commits receive strictly increasing sequences across
  arbitrary intervening steps, including rollback.
- It also checks the authority rules. An activation by any hart other than the
  one named in `prepare` is refused and leaves the machine unchanged
  (`unnamed_hart_cannot_activate`); once the grant's lifetime elapses no hart
  can use the identity (`expired_grant_refuses_every_hart`) while the operator
  still can (`grant_expiry_keeps_identity`); preparing again replaces identity
  and grant together (`prepare_binds_grant_to_fresh_identity`); every accepted
  activation came from the port or the named hart with the issued capability
  (`accepted_activation_was_authorized`). The port cannot acknowledge a
  candidate that carries an I/O cell, no hart but the successor's can
  acknowledge locally, nobody can acknowledge after the deadline, and a
  provisional successor is never rolled back before its deadline.
- `Positron/Sovereignty.lean` places that protocol inside a runtime that keeps
  gate memory, the M-mode timer/trap vector, and the operator port as independent
  reserves. It proves every accepted transition preserves those reserves and,
  if physical time advances and the reserved M-mode timer interrupt is
  delivered, an actuator opportunity occurs within one configured watchdog
  period from every well-formed state.

The model intentionally keeps `authority` as a separate state field instead of
deriving it from the phase. The preservation proof therefore checks that each
transition updates authority correctly rather than making the theorem true by
representation alone.

Descriptor v3 maps trusted cargo's commit cursors into a shared physical cell
whose bytes are not restored with predecessor RAM. `nextCommit` remains a
semantic monotonicity assumption: the concrete gate does not parse device
records or allocate packet sequences. The concrete enforcement corresponding
to `effectsEnabled`, however, is now present: activation withholds descriptor
I/O authority, the successor validates its semantic state using RAM, and only
its generation-bound local acknowledgement installs MMIO while ending rollback.
The theorem `provisional_cannot_commit` makes that boundary explicit.

The sovereignty liveness result also has an explicit boundary. Lean proves the
gate/runtime implication, not the hardware premise: it cannot establish that
silicon advances `mtime`, delivers M-mode interrupts, or lacks a hidden firmware
layer. Concrete correspondence is:

| Model field | Gate mechanism |
|---|---|
| `gateMemoryProtected` | `pmp::lock` and refusal of gate-overlapping cells |
| `machineTimerOwned` | `clint::arm` and a clamped `tick` program the timer. Every PMP layout denies S/U `msip` and `mtimecmp` and makes `mtime` read-only (`platform::RESERVED`), tested on QEMU. |
| `machineTrapVectorOwned` | M-mode `mtvec`; installable code is U/S only |
| `operatorPortOwned` | `trap::watchdog` services the UART port. Every PMP layout denies S/U the UART, tested on QEMU. |
| candidate recovery path | U/S privilege, absent direct routes, bounded deadline |

The live transition test observes a heartbeat while a provisional successor is
still fenced, then observes automatic rollback and resumed predecessor progress.
The [implementation review](../REVIEW.md#1-restore-operator-control)
records failures of timer and port ownership in the default RV64 layout.
The theorem applies to the modeled transitions. Its application to the
running gate depends on establishing those ownership premises.

[Servo.lean](Positron/Servo.lean) models arbitration over untrusted proposals. It covers output bounds, stale tickets, permit and deadline failure, and the four-sample qualification threshold. Timing, plant identification and compiled firmware are measured separately in QEMU.

## Conformance

The proofs above are about the model. The Rust engine in
[`gate/src/transition.rs`](../gate/src/transition.rs) is tested separately. The
conformance check connects them: it replays what a real gate did through
`Transition.step` and stops at the first event where the two differ.

```sh
(cd formal && lake build)                       # proofs and the `conform` executable
python3 -m tools.conformance corpus             # every committed recording and trace
python3 -m tools.conformance run TRANSCRIPT [--publish ADDR[:BIAS]]
python3 -m tools.conformance check formal/traces/handwritten/rollback.trace
python3 -m unittest tests.test_conformance -v   # includes a booted gate when QEMU is present
```

`conform` exits 0 when model and gate agree on every event, 1 at the first
disagreement, 2 for a malformed trace and 3 when a trace is inconclusive.
`tools/conformance.py` adds one more outcome before the checker runs:
`undetermined`, when the transcript does not fix the event sequence.

### Trace format

Plain text, one event per line, `#` starts a comment. The first significant
line is `positron-trace 1`. Unknown events and unknown fields are errors.

| Event | Meaning | Model action |
|---|---|---|
| `boot` | the gate starts from `State::new` | resets the model to `gateBoot` |
| `prepare constructor=none\|H` | port verb | `prepare` |
| `activate caller=port\|hart:H capability= generation= hart= io=` plus seven facts | port verb or local become | `activate` |
| `ack caller=port\|hart:H generation=` | port verb or local `PXACKNOW` | `ack` |
| `finalize generation=` | port verb | `finalize` |
| `commit actor=` | a world commits an external effect | `commit` |
| `deadline` | the acknowledgement deadline passes | `deadline` |
| `grant_expire` | the constructor grant's lifetime elapses | `grantExpire` |
| `timeout` | rollback of a provisional successor | `timeout`, from `provisional` only |
| `abandon` | the gate drops a prepared identity | `timeout`, from `prepared` only |
| `mutate` | `poke`, `run`, `park`, `route`, `tick` or a `sysreg` write | none: observes the phase |
| `observe` | a value read over the port | none |

An attempted action carries `gate=ok` or `gate=refused`, and a refusal may carry
`reason=` and `detail=`. An accepted `prepare` must state `issued_generation=`
and `issued_capability=`. Any event may state what the gate was observed to be
in afterwards: `phase=`, `authority=`, `effects=` (external-effect authority)
and `reserved=` (predecessor storage). The checker compares every field that is
present and counts what it compared. Every event states `src=observed` or
`src=inferred`. `attested=` lists activation facts taken from the gate's own
answer; `assumed=` lists fields supplied by an assumption about the workload.

Activation facts are computed, not copied from the outcome. `gate_untouched`,
`entries_legal`, `ownership_exclusive`, `lower_privilege`, `routes_absent` and
`deadline_bounded` come from the descriptor, the `hello` reply and earlier
`route` records. An accepted activation whose descriptor fails one of them is
reported as a disagreement. `pages_match` is always attested: the transcript
does not hold the cell bytes as the gate hashed them. For a local become
`ownership_exclusive` is attested too.

### Observed and inferred

A transcript holds port commands and replies. Three things the engine does are
never commands: the deadline rollback, a successor's own acknowledgement, and a
local become. The projection tracks which phases are consistent with the wire.
Each reply narrows that set: `prepare` is accepted only in RUNNING or PREPARED,
a refused `poke` carries the phase as its NAK detail, `finalize` is accepted
only in ACKNOWLEDGED. When a reply is impossible in the phase reached so far,
the projection inserts the hidden events that explain it and marks them
`src=inferred`. When two explanations fit it keeps both until a later reply
rules one out.

The result is `undetermined`, and no trace is written, when:

- the transcript ends with more than one explanation alive;
- `activate` was refused with `busy`, or with `bad_args` although every fact
  the transcript settles holds;
- a constructor hart froze at its `ecall` (a refused local become: no reason is
  sent, and the transcript does not say whether the identity survived);
- a local become is needed to explain a reply and its descriptor is not in the
  transcript;
- a transition verb failed outside the gate (`rig-closed`, an exception);
- a record is unreadable, a sequence number is missing, or the transcript was
  resumed.

**Inference can absorb two kinds of gate fault.** A gate that left PROVISIONAL
before its deadline looks, on the wire, like a legitimate rollback. A gate that
finalized without an acknowledgement looks like a local acknowledgement.
`tests/test_conformance.py::test_inference_absorbs_a_missing_ack_and_says_so`
shows the second case agreeing. The only signs are the `inferred` counts and,
for rollbacks, the host clock: the report gives the time between the `activate`
record and the evidence beside the descriptor's deadline. `t_wall` is advisory,
so this is corroboration and never a verdict. Closing the gap needs the gate to
report rollback, local acknowledgement and local become as port events.

### Known differences between the model and `transition.rs`

Each was checked on both sides. (a) means the projection maps it away, with the
reason that is sound; (b) means the model was extended and the proofs redone;
(c) means it is a disagreement or an unobservable outcome, reported here.

| # | Difference | Decision |
|---|---|---|
| 1 | The model booted with `nextCapability = 0`. `State::new` starts both counters at 1 with `current_generation = 0`. | (b) `Machine.boot` takes the first capability and every theorem holds for every origin. The checker starts from `gateBoot = Machine.boot 0 1`. A recording whose first capability is 0 is rejected. |
| 2 | The model lets `prepared` return to `running` on `timeout`. The gate never times PREPARED out on a clock. | (a) The trace has two events for the model step: `timeout`, accepted only from `provisional`, and `abandon`, accepted only from `prepared`. The gate takes the `prepared` edge only when an activation fails after capture (row 6), which is the "failure" half of DESIGN §10's `failure/timeout` edge. A `timeout` reported in PREPARED is a disagreement. |
| 3 | The gate refuses `ack` once the deadline has passed, before the rollback poll has run. The model accepted it until `timeout`. | (b) `provisional` carries an `expired` flag set by a new `deadline` action. `late_ack_refused`, `no_rollback_before_deadline` and `deadline_only_marks_expiry` are proved. The rollback now requires the flag. The window is short on a live gate; only `handwritten/rollback.trace` exercises it. |
| 4 | The gate refuses the port's `ack` for a descriptor with an I/O cell; only the successor's local `ack` installs it, and only from the descriptor's hart. | (b) `Candidate` has `hart` and `ioBearing`, `ack` has a caller, and `Caller.mayAck` is the rule. `port_cannot_ack_io_bearing` and `other_hart_cannot_ack` are proved. `live-remote` records the refusal. |
| 5 | Rust refusals carry BAD_STATE, STALE, BAD_ARGS, HASH_MISMATCH, ACCESS_FAULT or BUSY. The model has `none`. | (b), outside the proved step. `Conformance.portRefusal` predicts the reason in the order `transition.rs` checks, and `portRefusal_isNone_iff_accepted` proves it refuses exactly when `step` does. The checker compares the reason, and the detail for BAD_STATE (the phase code) and STALE (the stale number). A local caller gets no NAK. |
| 6 | Found here. A HASH_MISMATCH or ACCESS_FAULT refusal is sent after the predecessor has been captured, and undoing the capture moves PREPARED to RUNNING. The model's refusal leaves the machine unchanged. | (a) Projected as a refused `activate` followed by an inferred `abandon`. Sound because `activate_locked` returns these two reasons only after `restore_predecessor` succeeded. `live-remote` confirms it: the same capability is next refused with BAD_STATE detail 0. The gate test `test_hash_mismatch_restores_running_phase_and_consumes_identity` shows it is intended. |
| 7 | Found here. BAD_ARGS and BUSY from `activate` do not say whether the identity survived. BAD_ARGS comes from validation (PREPARED kept) or from staging after capture (RUNNING). BUSY comes before capture, after the undo, or with the undo incomplete; in `commit_successor` the phase can stay PROVISIONAL behind a NAK. | (c) A refusal that can hide a state change. The tool reports `undetermined` unless a computed fact explains the BAD_ARGS. The checker reports a `busy` activation as inconclusive. |
| 8 | BUSY from `prepare`, `ack` and `finalize` is returned before the phase changes (`finalize` may already have cleared some parked harts). | (a) Kept in the trace, counted under `environmental_refusals`, model state unchanged; later events test that. Not compared against the model, which has no such refusal. One `poke` was answered BUSY instead of BAD_STATE while recording; it did not recur in 12,000 further verbs and its cause is unconfirmed. |
| 9 | The model's `authority` moves to the candidate at `activate`. Rust's `current_generation` moves at `finalize`, and nothing reads it. | (a) The projection never uses `current_generation`; it is not on the wire. The model's `authority` corresponds to which world's harts run. It is observed only where a workload publishes its generation and the operator peeks it, which is an assumption about the workload, marked `assumed=authority`. The gate has no verb that reports phase or generation. |
| 10 | The gate refuses ordinary mutating verbs outside RUNNING and PREPARED. The model has no such action. | (a) `mutate` events. An accepted one requires `running` or `prepared`; a refused one must report the model's phase code. This is the most frequent phase evidence in the recordings. |
| 11 | The model has `commit` and `nextCommit`. The gate has no commit verb and does not parse device records. | (a) `effectsEnabled` is observed as the successor hart's `pmpio` when the descriptor carries I/O. `commit` events occur only in hand-written traces. The journals the control benches record are not projected. |
| 12 | The model's rollback is one step. `poll_timeout` can fail part-way and retry, leaving the gate PROVISIONAL past its deadline. | (a) for safety: the `expired` state is in the model and its invariants hold there. Nothing proves the rollback eventually runs. A stuck gate would show as a trace with `deadline` and no `timeout`. Not exercised. |
| 13 | A refused local become freezes the calling hart. The model says a refusal changes nothing. | (c) Hart run state is outside the model. The transcript shows only a trap event, so the tool reports `undetermined` (`live-local-refused`). |
| 14 | The constructor grant is in the model and not yet in the gate. At `88c9df4` any S-mode hart that presents the sequential capability can invoke the local become. | (b), designed ahead. Old recordings are projected with `constructor=` set to the hart the operator launched with the `PXBECOME` arguments, marked `assumed=constructor`. Two points to confirm when the Rust lands: the model lets the port activate an identity that also has a grant, and it models the grant lifetime as an event where the gate will compare a clock. |
| 15 | The gate refuses a descriptor whose successor hart is the hart executing the activation. | (a) Part of `entries_legal`. For a port caller the servicing hart is not in the transcript, so such a refusal would be `undetermined` under row 7. |
| 16 | The gate refuses `prepare` on counter overflow. The model's counters are unbounded. | (a) Unreachable: 2^64 prepares. |

### What the committed traces show

`formal/traces/recordings.json` lists the recordings, the assumptions each
projection needs and the counts the test asserts. The projected traces are
committed beside it and the test regenerates and compares them.

| Recording | Events (observed / inferred) | Inferred | Compared against the model |
|---|---|---|---|
| `bench/results/m5-transition` | 670 / 201 | boot, 100 deadline, 100 timeout | 260 issued numbers, 89 NAK phase codes, 30 published generations |
| `bench/results/control-handoff-v0` | 33 / 4 | boot, deadline, timeout, local ack | 4 issued numbers, 19 `pmpio` reads, 3 published generations |
| `bench/results/control-v0/authority` | 34 / 4 | boot, deadline, timeout, local ack | 4 issued numbers, 20 `pmpio` reads, 3 published generations |
| `bench/results/federate-v0/source` | 9 / 2 | boot, local ack | 2 issued numbers, 2 published generations |
| `bench/results/synthesis/federation/source` | 9 / 2 | boot, local ack | 2 issued numbers, 2 published generations |
| `recordings/live-remote` | 48 / 7 | boot, abandon, 2 deadline, 2 timeout, local ack | 21 port refusals: 24 reasons and 20 details including `mutate` |
| `recordings/live-local` | 16 / 5 | boot, 2 local become, deadline, timeout | 6 issued numbers, 2 published generations |
| `recordings/live-local-refused` | undetermined | | a refused local become |

All seven determined recordings agree with the model. The `live-*` recordings
were made for this check with `python3 -m tests.test_conformance record`, on the
gate image whose SHA-256 is in each transcript's first note, because no earlier
recording contains a refused transition verb or a local become. The five bench
recordings hold only accepted `prepare`, `activate`, `ack` and `finalize`.
Their activations are all port commands, so no caller had to be assumed; the
local acknowledgements are attributed to the descriptor's hart, which is in the
transcript. The transcripts under `bench/results/robustness/` and
`bench/results/adaptive-servo-v0/` contain no transition verbs, and
`robustness/transition.json` is a verdict whose transcript was not committed.

`formal/traces/handwritten/` holds traces written from the specification:
the scenarios named in the review (clean handoff, rollback, stale capability,
replayed descriptor, double activate, wrong-generation ack, finalize before
ack), I/O-bearing acknowledgement, failed validation and the constructor grant.
The nine `reject-*.trace` files are inconsistent on purpose and must be
rejected: a commit while provisional, authority unchanged after finalize, a
reissued capability, a rollback after acknowledgement, a rollback before the
deadline, a stale capability accepted, an unnamed hart activating, a refusal
that changes the phase, and a wrong refusal reason.

### What agreement does and does not establish

Agreement means that, for the recorded commands, the gate accepted and refused
what the model accepts and refuses, issued the numbers the model issues, and
reported the phase codes, refusal reasons, published generations and I/O
authority the model predicts. The model state the checker holds carries a proof
that it is `Reachable`, so `transition_safety` and the other invariants hold of
every state a successful replay passes through.

It does not establish:

- anything about events that left no trace on the wire, or about the inferred
  events beyond their consistency with later replies;
- that the gate enforces what the phase implies. Trace agreement checks the
  protocol state machine. It says nothing about register or device isolation
  on the target: whether PMP actually confines a successor, whether the
  predecessor's memory is intact after rollback, or whether a provisional
  world can reach a device;
- the premises of `Sovereignty.lean`. Its `reserves` (gate memory, machine
  timer, trap vector, operator port) are still not connected to hardware by
  this check, and the [review](../REVIEW.md#1-restore-operator-control)
  records live failures of two of them;
- the facts marked `attested`, the workload behaviour marked `assumed`, or any
  behaviour of the constructor grant on a real gate, which no build implements
  yet;
- timing. The model has no clock; `deadline` is an event.
