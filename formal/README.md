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
  numbers again, provisional worlds cannot issue the model's `commit`, and any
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
- A grant names a hart in the PMP world it held when it was named. A call from
  the same hart after its world changed is a `displaced` caller, refused in
  every state (`displaced_hart_cannot_activate`, `displaced_hart_cannot_ack`).
- `Positron/Sovereignty.lean` assigns an abstract effect to a grant. The
  assumptions in `afterGrant` describe how the validated descriptor and its
  privilege and route checks protect the reserves. Other protocol actions
  leave reserves unchanged by construction. Under those premises,
  `accepted_grant_keeps_reserves` follows from the acceptance checks.
  The counterexample `unvalidated_route_loses_plic_guarantee` shows what an
  unchecked route would cost in this model.
- Interrupt delivery is a separate input to `elapse`. With timely delivery,
  `no_timer_entry_less_than_one_period` proves that arbitrary accepted
  handoffs interleaved with partial advances of the clock cannot stretch
  the countdown. Any finite sequence with no timer entry takes less than
  one watchdog period. `missed_timer_keeps_current_control` shows why this
  needs the delivery premise. The bound concerns the opportunity to act.
  UART response time and physical interrupt latency have no such proof.

The model intentionally keeps `authority` as a separate state field instead of
deriving it from the phase. The preservation proof therefore checks that each
transition updates authority correctly rather than making the theorem true by
representation alone.

The 112-byte descriptor maps trusted cargo's commit cursors into a shared physical cell
whose bytes are not restored with predecessor RAM. `nextCommit` remains a
semantic monotonicity assumption: the concrete gate does not parse device
records or allocate packet sequences. The concrete enforcement corresponding
to `effectsEnabled`, however, is now present: activation withholds descriptor
I/O authority, the successor validates its semantic state using RAM, and only
its generation-bound local acknowledgement installs MMIO while ending rollback.
The theorem `provisional_cannot_commit` makes that boundary explicit.
Gate revision 5 checks the [platform RAM window](../gate/PLATFORM.md)
before hashing code or granting provisional shared access. A device alias
in that window would violate the premise. Writes to shared RAM survive
rollback. Other agents, including DMA devices, must be quiesced separately.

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
| `machinePlicOwned` | PMP reserves configuration and M-mode contexts. A direct reflex can still use its own S claim word. `route::service_external` handles at most four sources per turn. |
| candidate recovery path | U/S privilege, absent direct routes, bounded deadline |

The live transition test observes a heartbeat while a provisional successor is
still fenced, then observes automatic rollback and resumed predecessor progress.
The implementation review
recorded failures of timer and port ownership in the default RV64 layout at
`88c9df4`. [GATE-RECOVERY.md](../bench/results/GATE-RECOVERY.md) records their
repair, tested on QEMU and on no physical board.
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
| `prepare constructor=none\|H [admissible=0]` | port verb | `prepare`; none when `admissible=0` |
| `activate caller=port\|hart:H\|hart:H:displaced capability= generation= hart= io=` plus seven facts | port verb or local become | `activate` |
| `ack caller=port\|hart:H\|hart:H:displaced generation=` | port verb or local `PXACKNOW` | `ack` |
| `finalize generation=` | port verb | `finalize` |
| `commit actor=` | a world commits an external effect | `commit` |
| `deadline` | the acknowledgement deadline passes | `deadline` |
| `grant_expire` | the constructor grant's lifetime elapses | `grantExpire` while `prepared`; afterwards only the checker's copy of the gate's grant |
| `timeout` | rollback of a provisional successor | `timeout`, from `provisional` only |
| `abandon` | the gate drops a prepared identity | `timeout`, from `prepared` only |
| `mutate` | `poke`, `run`, `park`, `route`, `tick` or a `sysreg` write | none: observes the phase |
| `observe` | a value read over the port | none |

An attempted action carries `gate=ok` or `gate=refused`, and a refusal may carry
`reason=` and `detail=`. The reasons are `bad_state`, `stale`, `bad_args`,
`hash_mismatch`, `unauthorized`, `busy` and `access_fault`. A refused local
caller has a reason and no detail: it freezes with the refusal's number in
`tval`. `caller=hart:H:displaced` is hart H calling from a PMP world other
than the one the gate bound to it. `admissible=0` on a `prepare` says the
nomination fails the gate's own argument checks. An accepted `prepare` must state `issued_generation=`
and `issued_capability=`. Any event may state what the gate was observed to be
in afterwards: `phase=`, `authority=`, `effects=` (external-effect authority)
and `reserved=` (predecessor storage). The checker compares every field that is
present and counts what it compared. Every event states `src=observed` or
`src=inferred`. `attested=` lists facts taken from the gate's own answer
(activation facts, `world`, `admissible`); `assumed=` lists fields supplied by
an assumption about the workload.

The descriptor, `hello` and earlier `route` records determine
`gate_untouched`, `entries_legal`, `lower_privilege`, `routes_absent` and
`deadline_bounded` for the workshop. The projector includes the revision 5
RAM window and reserved devices in the entry checks. The descriptor can
disprove `ownership_exclusive` through an internal overlap. A live ownership
check also needs the other harts' state. Local become and revision 5 port
activations mark this fact gate-attested. Prior port recordings mark it
`assumed=ownership_exclusive`. The original transcripts remain unchanged.
`pages_match` takes the gate's word for the cell hash. On an early refusal
the gate may never reach the ownership check or hash. The projector marks
those unseen inputs as assumed when the model needs them. The Lean report
keeps computed, gate-attested and assumed activation facts separate.

### Observed and inferred

The revision 5 gate answers `sysreg phase` and `sysreg authority` under
the transition lease. The live tests wait for a running phase and compare
the generation directly, then read the restored PMP cell. Each read is
a separate observation. The port test also checks the recording without
any `--publish` option. A synthetic wrong generation after a rollback must
disagree. These checks observe the gate's report. They cannot show every
effect of the hardware state.

A transcript holds port commands and replies, and the events the operator
drained. Four things the engine does are in neither: the deadline rollback, a
successor's own acknowledgement, a local become that succeeds, and the moment
a grant's lifetime runs out. The projection tracks which phases are consistent
with the wire. Each reply narrows that set: `prepare` is accepted only in
RUNNING or PREPARED, a refused `poke` carries the phase as its NAK detail,
`finalize` is accepted only in ACKNOWLEDGED. When a reply is impossible in the
phase reached so far, the projection inserts the hidden events that explain it
and marks them `src=inferred`. When two explanations fit it keeps both until a
later reply rules one out.

A local call the gate refuses is observed, not inferred. The caller freezes,
and the trap event carries the refusal's number in `tval` and the call's
arguments in its register snapshot (`a7` says which call, `a0` to `a2` the
capability, descriptor address and length). The descriptor itself comes from
the `poke` that staged it. What each number settles, checked against
`activate_local` and `activate_locked`:

| `tval` | Meaning | State afterwards |
|---|---|---|
| 16 UNAUTHORIZED | the caller is not the named hart, its world changed, or there is no grant (RUNNING, or a remote-only `prepare`) | unchanged; nothing the caller supplied was read |
| 15 STALE | the grant expired, or in PREPARED the capability or generation is not the prepared one | unchanged; with the right numbers the projection infers `grant_expire` |
| 13 BAD_STATE | the caller holds a live grant and the phase is not PREPARED | unchanged |
| 14 HASH_MISMATCH | the staged bytes differ | identity and grant dropped: an inferred `abandon` |
| 4 BAD_ARGS | ownership or validation failed before capture, or staging failed after it | unchanged if a fact the transcript settles is false; otherwise undetermined |
| 11 BUSY, 12 ACCESS_FAULT | the lock, a hart that did not answer, an unreadable descriptor, or an unreadable cell | undetermined |

A refused `PXACKNOW` never changes the phase and is projected as a refused
`ack`.

Which contract a recording was made under comes from `hello`: the gate
reports `gate_ver` 4 from the commit that made grants part of its contract
(`0ea61fe`). At 4 and above grants are enforced: a `prepare` with no
constructor gives no hart the local become, and no constructor is ever
assumed. Below 4 the old rule applies: a hart the operator launched with the
`PXBECOME` arguments is taken as the constructor and the field is marked
`assumed=constructor`. A `hello` with no `gate_ver`, or a recording with no
`hello`, falls back to the recording's contents: a `prepare` that names a
constructor, or a frozen caller with a refusal number, means grants are
enforced. (A recording with no `hello` is undetermined for another reason: its
starting state is unknown.) The report and the trace header state the rule
applied and its ground on a `grant rule:` line.

The result is `undetermined`, and no trace is written, when:

- the transcript ends with more than one explanation alive;
- `activate`, from the port or a hart, was refused with `busy`, or with
  `bad_args` although every fact the transcript settles holds. One cause of
  the second kind is in the recordings' own history: a local become is
  refused while another running hart holds part of the constructor's cell;
- a local become was refused with `access_fault`, which the gate gives both
  for an unreadable descriptor (nothing changed) and for an unreadable cell
  (identity dropped);
- a local become was refused with anything but UNAUTHORIZED, STALE or
  BAD_STATE and the descriptor it presented is not in the transcript, or with
  STALE and the right capability when the descriptor is missing;
- a hart froze at an `ecall` with BAD_ARGS, BUSY, ACCESS_FAULT or
  HASH_MISMATCH while an identity is prepared and the event has no register
  snapshot to say which call it made;
- a constructor froze with `tval` 0 on a gate below version 4, which sent no
  reason;
- `hello` reports a version below 4 and the recording names a constructor or
  carries a refusal number. `intermediate-v3-refusals` is such a recording,
  from an unreleased build between the two contracts;
- a local become is needed to explain a reply and its descriptor is not in the
  transcript;
- a `portdrops` read is nonzero: the gate abandoned a frame on a stalled port,
  and a reply or trap event may be missing;
- a transition verb failed outside the gate (`rig-closed`, an exception);
- a record is unreadable, a sequence number is missing, the transcript was
  resumed or its ending is incomplete. A linked transcript needs its
  matching `.seal`. Legacy recordings from before the link format lack
  that check, so a missing final line can go undetected.

**Limits of inference.** When a phase read or a guarded refusal still
shows PROVISIONAL after a mutation, and there has been no fresh prepare
or reset, a rollback cannot explain the accepted mutation. Lean reports
the disagreement even if the elapsed time exceeds the deadline.

Without that observation, an accepted mutation or a premature return
from PROVISIONAL can look like a rollback. When an explanation requires a
deadline before the host interval could support it, the projector returns
`undetermined` and emits no trace. This includes the test that accepts a
`poke` 36 μs into a five-second window. The host clock excludes the
activation round trip and can differ from the gate's clock. A sufficient
host interval still cannot establish the actual deadline. A gate that
finalized without an acknowledgement can look like a local acknowledgement.
`tests/test_conformance.py::test_inference_absorbs_a_missing_ack_and_says_so`
shows that case agreeing. Phase reads can corroborate the resulting state.
They cannot identify every action in the interval between two reads.
A refused local call is a trap event. It reaches the recording only if
the operator drains events and the gate did not drop the frame, so a recording
that means to show its refusals should end with a `portdrops` read of 0, as
the `grant-*` recordings do.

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
| 5 | Rust refusals carry BAD_STATE, STALE, BAD_ARGS, HASH_MISMATCH, ACCESS_FAULT, BUSY or, for a local caller only, UNAUTHORIZED. The model has `none`. | (b), outside the proved step. `Conformance.portRefusal` predicts a port verb's reason in the order `transition.rs` checks, and `portRefusal_isNone_iff_accepted` proves it refuses exactly when `step` does. The checker compares the reason, and the detail for BAD_STATE (the phase code) and STALE (the stale number). `Conformance.localReasons` does the same for a frozen local caller, which reports a number and no detail; `localReasons_nil_iff_accepted` is its proof. `activate_local` checks the caller's descriptor and ownership (BAD_ARGS) before the phase and the capability, and a trace cannot say which check a false fact belongs to, so when a structural fact is false and the call is also stale or out of phase the table accepts either reason. |
| 6 | Found here. A HASH_MISMATCH refusal, and an ACCESS_FAULT from the port's `activate`, are sent after the predecessor has been captured, and undoing the capture moves PREPARED to RUNNING and clears the grant. The model's refusal leaves the machine unchanged. | (a) Projected as a refused `activate` followed by an inferred `abandon`. Sound because `activate_locked` returns these only after `restore_predecessor` succeeded. `live-remote` and `grant-port` confirm it for the port: the same capability is next refused with BAD_STATE detail 0. `grant-refusals` confirms it for a constructor: after HASH_MISMATCH the same hart is UNAUTHORIZED. So a grant is consumed by this refusal, though by no other that was recorded. The gate test `test_hash_mismatch_restores_running_phase_and_consumes_identity` shows it is intended. |
| 7 | Found here. BAD_ARGS and BUSY from `activate`, and ACCESS_FAULT from a local become, do not say whether the identity survived. BAD_ARGS comes from validation or local ownership (PREPARED kept) or from staging after capture (RUNNING). BUSY comes before capture, after the undo, or with the undo incomplete; in `commit_successor` the phase can stay PROVISIONAL behind a refusal. A port caller gets a detail word that narrows this; a frozen local caller gets only the number. | (c) A refusal that can hide a state change. The tool reports `undetermined` unless a computed fact explains the BAD_ARGS. The checker reports a `busy` activation as inconclusive. |
| 8 | BUSY from `prepare`, `ack` and `finalize` is returned before the phase changes (`finalize` may already have cleared some parked harts). | (a) Kept in the trace, counted under `environmental_refusals`, model state unchanged; later events test that. Not compared against the model, which has no such refusal. At `88c9df4` every verb took the transition lock with one attempt and a parked hart's deadline poll could win it: one `poke` was answered BUSY while recording `live-remote`. The gate now waits up to 10 ms (`LOCAL_LOCK_WAIT_US`), and no BUSY appears in the `grant-*` recordings. |
| 9 | The model's `authority` moves to the candidate at `activate` while Rust's `current_generation` changes at `finalize`. | (b) Revision 5 keeps execution authority separately and reports it at 0x7c5. The phase is readable at 0x7c4. A generation seen through a workload's publication still carries `assumed=authority`. |
| 10 | The gate refuses ordinary mutating verbs outside RUNNING and PREPARED. The model has no such action. | (a) `mutate` events. An accepted one requires `running` or `prepared`; a refused one must report the model's phase code. This is the most frequent phase evidence in the recordings. |
| 11 | The model has `commit` and `nextCommit`. The gate has no commit verb and does not parse device records. | (a) `effectsEnabled` is observed as the successor hart's `pmpio` when the descriptor carries I/O. `commit` events occur only in hand-written traces. The journals the control benches record are not projected. |
| 12 | The model's rollback is one step. `poll_timeout` can fail part-way and retry, leaving the gate PROVISIONAL past its deadline. | (a) for safety: the `expired` state is in the model and its invariants hold there. Nothing proves the rollback eventually runs. A stuck gate would show as a trace with `deadline` and no `timeout`. Not exercised. |
| 13 | A refused local become or local acknowledgement freezes the calling hart. The model says a refusal changes nothing. | (a) for the protocol state: the freeze is reported as a trap event with the refusal's number, and the projection makes it an observed refused `activate` or `ack`. The table under "Observed and inferred" says which numbers settle the state. The hart's run state stays outside the model: a frozen constructor is the operator's to restart, and `grant-refusals` restarts one after each refusal. `live-local-refused`, recorded before refusal numbers, stays `undetermined`. |
| 14 | At `88c9df4` any S-mode hart that presented the sequential capability could invoke the local become. The gate now takes the constructor in `prepare` (`0c129e6`), as the model does, and reports `gate_ver` 4 for that contract (`0ea61fe`). | (b) At version 4 and above the projection uses the recorded `constructor` argument and assumes nothing. Recordings from a gate below version 4 are projected as before, with `constructor=` set to the hart the operator launched and marked `assumed=constructor`. Confirmed against the Rust and recorded in `grant-refusals`: the port activates an identity that carries a live grant, one whose grant expired, and a remote-only one; `transition::activate` has no grant check. |
| 15 | The gate refuses a descriptor whose successor hart is the hart executing the activation. | (a) Part of `entries_legal`. For a port caller the servicing hart is not in the transcript, so such a refusal would be `undetermined` under row 7. |
| 16 | The gate refuses `prepare` on counter overflow. The model's counters are unbounded. | (a) Unreachable: 2^64 prepares. |
| 17 | A grant's lifetime is a clock in the gate: every local become compares `mtime` with the expiry. In the model it is the event `grantExpire`. | (a) The projection infers `grant_expire` from the one thing that shows it: the named hart, in its own world, presenting the prepared capability and generation, frozen with STALE. `activate_local` has no other cause for that. The event is marked inferred and the report puts the host time since `prepare` beside the lifetime (advisory). An expiry nobody tests leaves no event, and needs none: only a local become can tell. Recorded once, with a 1 ms grant. |
| 18 | The gate binds a grant to the hart and to `[pmpcell, pmpio, pmpshared]` as they were at `prepare`, and compares them on every call. Restoring the world restores the right. The model's grant named a hart only. | (b) `Caller.displaced` is a hart outside the world the gate bound to it; `displaced_hart_cannot_activate` and `displaced_hart_cannot_ack` prove it is refused in every state with the machine unchanged. The projection computes the change from `sysreg` writes to that hart after the `prepare`; where the transcript lacks the old or the new value it takes the gate's word and marks `attested=world`. `grant-refusals` records both halves: UNAUTHORIZED after `pmpshared` is cleared, success on the same grant after it is written back. `ack_local` makes the same comparison for a successor; no port verb can change a world while PROVISIONAL, so that half is reached only in the hand-written trace. |
| 19 | The gate keeps the grant until `finalize`, a rollback or the next `prepare`, and an expired grant still names its hart. The model keeps a grant only while `prepared` and forgets an expired one. | (a) No accepted step depends on the difference: a local become needs PREPARED and a live grant on both sides. It decides only which number a refused hart gets: BAD_STATE or STALE for the grant's hart, UNAUTHORIZED for anyone else. The checker carries the gate's copy (`GateGrant`) beside the model for that purpose and stops if the two ever name different live harts. Exercised by `handwritten/local-refusal-reasons.trace` only: the operator cannot launch a hart while PROVISIONAL, so no recording has a grant holder refused there. |
| 20 | The gate refuses a `prepare` that names an absent hart, a hart with no cell, or a lifetime under 1 ms, with BAD_ARGS after the phase check. The model's harts are abstract and every nomination is accepted. | (a) with an explicit field. The projection writes `admissible=0` when the `hello` hart count, the lifetime or a recorded `pmpcell` of zero shows it, and `attested=admissible` when only the refusal does. For such an event the checker does not step the model; it requires a refusal with the reason the phase calls for. A nomination the transcript shows to be admissible and the gate refused is a disagreement, as is an inadmissible one it accepted. Recorded three times. |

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
| `recordings/live-local-refused` | undetermined | | a refused local become with no reason sent |
| `recordings/grant-port` | 48 / 7 | boot, abandon, 2 deadline, 2 timeout, local ack | the `live-remote` scenario on the gate with grants: 21 port refusals |
| `recordings/grant-local` | 16 / 5 | boot, 2 local become, deadline, timeout | 6 issued numbers, 2 published generations; the constructor is the one `prepare` named |
| `recordings/grant-refusals` | 68 / 6 | boot, 3 local become, grant expiry, abandon | 9 refused local becomes (5 UNAUTHORIZED, 2 STALE, BAD_ARGS, HASH_MISMATCH), 3 refused nominations, 16 issued numbers, 6 published generations |
| `recordings/intermediate-v3-refusals` | undetermined | | the `grant-refusals` scenario on a build that enforced grants while still reporting version 3 |

All ten determined recordings agree with the model. The five bench recordings
hold only accepted `prepare`, `activate`, `ack` and `finalize`. Their
activations are all port commands, so no caller had to be assumed; the local
acknowledgements are attributed to the descriptor's hart, which is in the
transcript. The transcripts under `bench/results/robustness/` and
`bench/results/adaptive-servo-v0/` contain no transition verbs, and
`robustness/transition.json` is a verdict whose transcript was not committed.

The `live-*` recordings were made at `88c9df4`, before grants, because no bench
recording contains a refused transition verb or a local become. They are kept
as recorded. `live-local` and `live-local-refused` cannot be made again: the
current gate refuses their unnamed constructor. `live-local` projects to the
same events as before; the comment on its first inferred become now names the
right `run` record (the earlier projection looked launches up by capability,
and both of its sessions issued capability 1).

The `grant-*` recordings were made on the gate that reports version 4.
Each transcript's first note has the image's SHA-256 and its last command
reads `portdrops` as 0. `python3 -m tests.test_conformance record` now
puts a fresh run under `build/conformance-*/` and preserves prior inputs.
`intermediate-v3-refusals` is the first recording of the refusal scenario,
made on an unreleased intermediate build that enforced grants while `hello`
still said 3. It is kept, labelled, as the case the version rule must not
guess about: under the grant rule it agreed with the model, and it is now
reported undetermined because its version and its contents disagree.
`grant-refusals` is, in order: a become with nothing prepared; a remote-only
identity refused to a hart and then activated by the port; an unnamed hart
refused and the named one then succeeding on the same grant; a 1 ms grant
expiring and the port activating its identity; a changed world refused and the
restored world succeeding; the port activating an identity with a live grant;
a descriptor naming the caller's own hart refused, a wrong capability refused,
and the corrected call succeeding inside one grant; three inadmissible
nominations; and a hash mismatch that spends identity and grant.

`formal/traces/handwritten/` holds traces written from the specification:
the scenarios named in the review (clean handoff, rollback, stale capability,
replayed descriptor, double activate, wrong-generation ack, finalize before
ack), I/O-bearing acknowledgement, failed validation, the constructor grant,
and every refusal number a local caller can freeze with.
The fourteen `reject-*.trace` files are inconsistent on purpose and must be
rejected: a commit while provisional, authority unchanged after finalize, a
reissued capability, a rollback after acknowledgement, a rollback before the
deadline, a stale capability accepted, an unnamed hart activating, a refusal
that changes the phase, a wrong refusal reason, a displaced hart activating,
an expired grant used, an unnamed hart told STALE, a grant that survives a
rollback, and an inadmissible nomination accepted.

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
  timer, trap vector, operator port and PLIC) are still not connected to hardware by
  this check. The review recorded
  live failures of two of them at `88c9df4`; their repair is tested in
  `tests/test_gate_boot.py`, on QEMU;
- the facts marked `attested` or the workload behaviour marked `assumed`;
- grant behaviour that no recording reached: a grant holder refused while
  PROVISIONAL or ACKNOWLEDGED, a grant expiring there, a refused local
  acknowledgement, and a local become answered BUSY, ACCESS_FAULT or an
  unexplained BAD_ARGS. The first three are covered by hand-written or
  synthetic traces only; the last are reported as undetermined;
- that a recording is complete. A trap event the gate dropped, or that the
  operator never drained, removes a refused local call without a trace;
  `portdrops` shows the first case and nothing shows the second;
- timing of transition events. The transition checker consumes `deadline`
  and `grant_expire` as events. The separate watchdog model has a clock.
