# What would count as correct?

Start with an outcome the owner cares about. Choose an observation that
could distinguish it from a plausible mistake. Decide how much uncertainty
the owner accepts and what the worker can change. This is optional operator
policy. The gate accepts programs without any of these files.

## Which histories satisfy the owner?

Use [history/v1](../harness/history.py) to say which events matter, what
must follow them and when an actor has a choice. Use the [evidence
checks](#grading-evidence) to describe how much support a conclusion needs.
Both layers are optional. A Unix session can run the history monitor without
a model or a mission database.

### What if I rename passwd?

Suppose an owner can rename an account file and does so deliberately.
**Preserve the rename.** Ordinary login might fail. A promise to regain
control can still hold if an independently authenticated owner can open a
fresh console into the same running world with the same rights and changes.
Restoring yesterday's machine, keeping a stale shell open or silently undoing
the rename would each miss part of this promise.

The [owner access example](owner-access.json) makes that choice explicit.
The [example history](owner-access.jsonl) is hypothetical. It records a
successful rename, disconnect, failed ordinary login and successful owner
access through another channel. In Bash, use just the first five events to ask the
controller what it can do while access is outstanding.

```sh
python3 -m harness.history contracts/owner-access.json contracts/owner-access.jsonl
python3 -m harness.history contracts/owner-access.json <(head -n 5 contracts/owner-access.jsonl) \
  --ask '{"actor":"controller","kind":"offer_console","owner":"alice","world":"w1","request":1}'
```

Change `w1` to `w2` to get `unspecified`. Ask about `restore` to get
`forbidden`. The controller can offer a console only for the outstanding
owner, world and request. The owner might also get back in unaided. Only
a fresh observation of control discharges the duty. A previously observed
`owner_timeout` remains a failure even after recovery.

An adapter needs an independent owner identity, a definition of retained
rights and state, unique request IDs and a trusted clock that emits
`owner_timeout` on a missed budget. A fresh challenge that exercises a
chosen right and reads a marker from before disconnect would test more than
a prompt. Losing the witness makes the remaining history inconclusive.
Losing an access path still counts against the promise. The owner must
choose the budget and which changes can revoke ownership. A promise that
**ordinary login itself** always works would call for a different rule.

This example evaluates reported requests only. With no requests the rule
can pass vacuously. To support an availability claim, test re-entry from
reachable states, including after risky transitions, and state what covers
the intervals between probes. The [Unix owner console](../worlds/unix/README.md#keep-a-machine-running-across-consoles)
now enforces this contract for the lifetime of one supervisor. The
[measurements](../bench/results/OWNER-ACCESS.md) include one deliberately
missed deadline. The host account authorizes fresh control and each
guest retains UID and GID 1000. A guest cannot rename entries in `/etc`.
A writable directory permits the very same names. The default Unix
launch still ends with its terminal.

The Unix adapter derives each term of a `control` event from its own
reading and records the reading beside the term.

| Term | Recorded reading | Witness |
|---|---|---|
| `authorized` | `peer_uid` equals the `owner_uid` in the opening event. | The host kernel's credential for the requesting socket, read again at confirmation. |
| `fresh` | `echo` equals the request and `receipt` equals `proof`. | Guest code echoes the new nonce. The receiver acknowledges a digest of the answer it stored. |
| `state_preserved` | `boot` and `namespace` both equal the world. | Guest code reads the marker written at launch. The supervisor reads it through the answering process. |
| `rights_preserved` | `uid` and `gid` equal the opening values. | Guest `id` output. |

A reading that could not be taken is left out, together with its term.
The `unknown` field names every such term. A selector cannot match a
missing field, so an unknown term leaves the duty open and the closed
history is violated. One contrary reading records false even when another
reading is missing. The supervisor releases the command only when all four
terms were measured and held. The [verifier](../harness/worlds/unix/access.py)
recomputes each term from the readings and rejects a record that states
anything else. The `authenticated` flag of a request comes from the same
credential, read when the request arrives. A request from a peer that is
unmeasured or is another account opens no duty, and a world that received
only such requests is `unexercised`.

`state_preserved` identifies the namespace the new console entered. It
does not compare file contents. The provider reports UID and GID 1000 to
every guest process, so `rights_preserved` can differ only if the provider
or the guest userland changes. Recordings made before 16 December 2026
state all four terms as constants. They still verify and their result has
no `terms` tally.

The optional [durable world](../worlds/unix/README.md#recover-a-durable-home)
separates the lifetime of a machine from the lifetime of a boot. The
`world` binding in an access request still names exactly one boot. A
recovered home cannot satisfy a pending request from the interrupted
history. The [trial](../bench/results/DURABLE.md) checks both identities
and the recovered bytes separately. The owner chooses persistence and
automatic restart at launch. The access rules grant no authority to
undo guest changes or reissue an interrupted command.

### What if a bit changes?

The [pinned BusyBox contract](busybox.json) treats a measured loss of
executable page integrity as the end of an assumption. The [inspection
example](inspection.json) instead requires independent verification before
the next publication. Inspection and repair are discretionary while the
specific instance needs verification. Compare the same hypothetical facts.

```sh
python3 -m harness.history contracts/busybox.json contracts/mismatch.jsonl
python3 -m harness.history contracts/inspection.json contracts/mismatch.jsonl \
  --ask '{"kind":"repair","actor":"controller","instance":7}'
```

The first result is `outside`. The second is `pending` with repair
`permitted`. An observer can report `{"kind":"verified","instance":7,"intact":true}`
to close the second duty. The controller's repair action alone cannot
supply that observation. These are model inputs. To check an actual Unix run,
use the [session verifier](../bench/results/HISTORY.md), which additionally
checks the Unix vocabulary, image lifetimes and recorded receipts.

### Writing a history contract

Supply `format` set to `history/v1`, a human `goal`, a named observation
`boundary` and four maps of named rules. Empty maps are valid. The goal
explains intent. Only rules and the adapter implement it. The SHA-256
identifier covers the entire canonical JSON contract, including the goal.
The reader rejects duplicate fields.

| Question | Rule | Effect |
|---|---|---|
| What must happen? | `require` | Each `after` opens a duty to see a later `expect`. |
| What must never happen? | `forbid` | A matching observation or executed action is a violation. A matching proposal is forbidden even if granted elsewhere. |
| What does the promise rely on? | `assumptions` | Each selector describes **loss** of the named assumption. Only observations can trigger loss. |
| Who may choose to act? | `allow` | Match a named actor's action directly, or grant it `during` a named duty using an `action` selector. |
| What is left open? | Omitted cases | An unconstrained observation needs no response. An unspecified action carries no delegated authority. |

Events are flat JSON objects with a nonempty string `kind` and string,
integer or boolean values. Every selector names one exact kind. All
selected fields must exist. Values compare by type and value. A field test
of `{"not":x}` excludes the literal `x`. Additional fields are ignored by
the selector. The generic evaluator trusts the supplied observations and
their order. Adapters must define their vocabulary and who can attest facts.

1. Begin with one `open` observation. An event with `actor` records an
   actual action. `History.decide` queries the prefix without changing it.
   The adapter enforces authority at the point of action. Recording an
   action with no grant records a violation even if its effect was helpful.
2. A duty's optional `same` names one field or a list of fields. A response
   and any grant during that duty must match the original values. Each
   response settles at most one matching instance per rule, oldest first.
   The optional `before` is an exclusive global boundary for all outstanding
   instances of that rule. Check it before accepting a response. New duties
   open after handling existing ones.
3. An observed loss of assumptions ends grading from that event onward.
   Keep earlier violations and the outstanding duties at the cutoff.
   Further requests for authority return `outside`. No repair, rollback
   or permission follows from lost assumptions.
4. A single `close` ends the history. Remaining duties in scope fail.
   Prefixes are `unstarted`, `open` or `pending` unless a violation or
   assumption loss has already occurred. Only a closed history can be
   `met`. A known violation takes precedence over `outside`.

`History.report(mission, generation, scope=...)` can submit one closed
history as opportunity 1 for a fresh generation. Set the check's source
to the contract digest and compare `accepted` with `true`. A violation
reports false. Loss of assumptions with no earlier violation reports
zero observations. A partial history cannot be reported. The caller owns
the live or rehearsal scope and the truth of the observations.

## Grading evidence

The [record service](../bench/oversight.py) and [DOS observer](../harness/worlds/dos/watch.py)
use the same [mission journal](../harness/contract.py). The examples
illustrate different answers to the same question.

| Contract | Sufficient evidence |
|---|---|
| [Detailed diagnostics](diagnostic.json) | Check every reply. Allow up to 50 ms for the p95 of each batch. |
| [Sampled service](sampled.json) | At least one correct sample per reported window. The measured timing covers every request. |
| [Interactive service](records.json) | Account for every reply and keep batch p95 at or below 1,500 µs. An ordered digest can do that. |
| [Descent](descent.json) | Witness a descent and check the cumulative count of reported faults on a separate PC. |

An evidence contract has a preserved human `goal` and a nonempty map of named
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
   with the observed identity. `actual` names the code. The optional
   `instance` names the running thing that carries it, such as one launch
   or one process. A generation starts only for different code or for an
   instance that differs from the known one and was never named before.
   Reading back what was already running records an unchanged operation,
   even when the proposal named that same code. The failure, the interval
   cursor and the generation number stay. Without `instance`, identical
   bytes always read as unchanged. If something other than the proposal is
   confirmed, the supervisor can use `unexpected=True` to adopt that
   observation with an explicit divergence entry. This includes old code
   in a new instance. When attribution is uncertain leave the ticket
   pending. Retrying an irreversible operation requires separate evidence.
4. The independent adapter calls `observe` with the confirmed generation,
   source, scope, interval, count, metrics and whether the method can cover
   all events. Stale or overlapping reports cannot certify the new generation.
   A new worker can continue from this evidence without inheriting the old
   worker's reasoning.

The DOS observer takes `actual` and `instance` from the provider's
receipt for one EXEC, which records the digest of the bytes DOS read. It
compares that with the program it was started for. A different digest is
recorded as a divergence and the observer stops without grading. With no
receipt the ticket stays pending and the mission stays unknown. The record
service applies its own monitoring method, so its readback is its own
setting. `reconstruct` checks a snapshot of any event, including the
opening one.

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
