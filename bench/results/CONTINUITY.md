# Evidence and recovery when the controller changes

On 15 December 2026 three runs of the same record service ended under
three different monitoring policies. A separate PC exercised two revisions
of one DOS game. These are scoped experiments on a single Linux host with
QEMU 10.2.1. The recordings identify the starting revision `9559623` plus
the working changes published alongside this report. All workers used
local code. No inference service was called.

## Reproduce

From the repository root with the [build prerequisites](../../README.md#running)
installed, use fresh work directories.

```sh
./positron build gate dos-drive user-relay
./positron bench oversight --workdir run/check
./positron bench oversight --contract contracts/sampled.json --workdir run/sampled
./positron bench oversight --contract contracts/diagnostic.json --workdir run/diagnostic
./positron bench rehearse --workdir run/preview
./positron dashboard --open
```

The rehearsal needs the [DOS setup](../../worlds/dos/README.md), Xvfb,
XTest, XComposite, xwininfo and xprop. The recorded trials can be checked
offline without launching any guest, model or recorded checker.

```sh
for trial in every sample unchanged; do
  ./positron bench oversight --verify "bench/results/continuity/$trial"
done
./positron bench rehearse --verify bench/results/continuity/game
python3 -m bench.robustness
```

## What the service did

A separate client sent numbered requests over a local sequenced socket.
Each requested a sector and a classification from the [running RV64
service](SYNTHESIS.md). The client measured round trips and intervals
between replies. It hashed the ordered ticket, action and bytes of each
64-reply batch. The private journal lets an offline grader regenerate and
check the complete stream even when the online worker saw only a sample.
The original data come from a deterministic fixture. The client and
controller are separate processes under the same host account.

The starting diagnostic checked each response and deliberately delayed it
by 3 ms. This injected cost makes the problem reproducible. The scripted
worker tries sampling when the initial assessment falls short. On that
change the supervisor kills the worker, starts its successor with the pending
intent, checks the selected method and tries a late proposal under the
retired epoch. The successor can select a whole-batch digest if the sample
leaves the contract unresolved. The local supervisor and service stay up
throughout. The independent process checks the result, with no assumption
that a completed command fulfilled its prediction.

| Contract and receipts | Replies | Outcome of inspecting 8 of 64 | Last active method | Last batch p95 | Largest client gap across run |
|---|---:|---|---|---:|---:|
| [Every reply](continuity/every/mission.jsonl) | 1,280 | Unknown for 17 batches | Ordered digest | 59.888 µs | 21.729 ms |
| [Sample allowed](continuity/sample/mission.jsonl) | 192 | Met | Sample | 93.044 µs | 20.364 ms |
| [Detailed diagnostics](continuity/unchanged/mission.jsonl) | 64 | No change requested | Initial inspection | 3,472.125 µs | 13.327 ms |

All **1,536 replies** verified offline. The two interactive contracts
require a batch p95 at or below 1,500 µs. Detailed diagnostics permits
50,000 µs. Its first batch already passed, so the supervisor requested
zero worker decisions. The other runs had one recorded process kill
each. No gate commands or observed traps occurred in the service interval.
The digest covered the final 64 replies of the stricter run. Earlier
generations retain one failure and one unknown result in the journal.

The [client timings](continuity/every/client.jsonl) include the 3 ms
injection. The interval between replies also includes journal flushes,
worker startup and client bookkeeping. A contract about pauses can check
`gap_us` from the clock source. A p95 contract alone can miss long stalls.
The [earlier one-second delay](ROBUSTNESS.md#new-live-measurements) remains
unexplained. The new trials neither reproduce it nor establish a deadline
bound. Batch hashing still requires processing every byte locally. It
reduces the information the worker receives, and a mismatch would need
further diagnosis.

The [runner](../oversight.py) supports an explicit `--model NAME` through
the existing adapter using `OPENAI_API_KEY`. This sends contract, evidence,
inherited intent and method descriptions to the configured model service.
The action space contains three monitoring strategies. The default worker
is scripted, the injected disturbance is described to the model and the
two replies share a reference generator. No result here establishes blind
diagnosis or superiority of model judgment.

## Playing ahead

Each [rehearsal](../operator/rehearse.py) launched a fresh POSITRON-backed
drive and MS-DOS PC in a private display. The driver typed identical
keys, waited five seconds after the final key and requested a clean exit.
The checker observed the game window. The [contract](../../contracts/descent.json)
asked for a witnessed descent and zero reported faults.

| Candidate | Screen samples | Result |
|---|---:|---|
| [Regression](continuity/game/regression/result.json) | 188 | Failed. A sentry remained at (14, 11) over an opening at (14, 12). |
| [Corrected](continuity/game/corrected/result.json) | 193 | Met. One descent was observed with zero reported faults. |

Both revisions already existed. The test used a known fault fixture and
a prepared input sequence. No player session was altered. The rehearsal
starts at program entry on a fresh disk. It cannot predict arbitrary user
input, duplicate a running PC's hidden state or certify a later live session.
Offline verification checks the executable identity, checker identity,
journal and recorded assessments. Pixels are discarded. The checker itself
and the accuracy of individual screen interpretations remain assumptions.

## Regression checks from the review

The [original probes](robustness/probes.json) and
[current results](continuity/probes.json) use the same temporary fixtures.
The late queued change no longer runs, a missing or unreadable interior
write stops replay before the first change, an unrelated trap diverges,
and a long final record resumes with sequence 2. Preflight snapshots the
history and binds command payloads in memory. A torn final line permits
explicit prefix replay. A complete missing suffix still requires outside
evidence. Lost side effects after a supervisor crash are outside this test.

**Note, 2026-12-16.** The paragraph above describes the transcript tools
as they were when these probes were recorded. Re-running the probes gives
the same [results](continuity/probes.json). Six things about
[replay](../../harness/transcript/replay.py), the
[writer](../../harness/transcript/writer.py) and the
[differ](../../harness/transcript/differ.py) have changed since, and two of
them mean an earlier "replayed without divergence" claimed less than it said.

- Replay used to poll for events only when the recording expected one. A
  command-only recording replayed on a machine that trapped was reported as
  matched. Replay now drains the rig with a zero timeout after every command
  and watches for 0.5 s after the last record. A discrete event the
  recording does not have is a divergence that names the event, in strict
  and in loose replay. `tick` and `uart` stay exempt. The result text states
  the window. An event that arrives after the window is not seen. A
  recording that stopped watching before its own machine trapped now fails
  strict replay against an identical machine, and the report says that this
  is one of the two possible readings.
- A transcript reopened after a torn final line could never be validated or
  replayed again. The writer now leaves the damaged bytes in place and
  writes a `gap` record after them with their offset, length and hash.
  Validation lists it as one "explicit gap" entry and no longer as an
  unparseable record. `validate(path, allow_gaps=True)` leaves it out.
  Replay re-issues nothing for the lost record, replays the records on both
  sides on the same machine and compares all of them. A later divergence
  names the gap as its first suspect. A match says that the final machine
  state is not established. An unparseable line with no marker, or a marker
  whose bytes were edited or removed, is still refused before the first
  write. A clean reopen writes no marker.
- A `hello` that arrives in the middle of a session is a reboot. It was
  dropped from the transcript. It is now an event record, and a reboot on
  one side only is a divergence.
- Two writers on one path produced sequence 0, 1, 1, 2. The writer now holds
  an exclusive `flock` for its lifetime and the second opener gets
  `TranscriptLocked`. There is no lock on a platform without `fcntl`.
- `positron diff` counted every `tick` and `uart` record, so two identical
  gate sessions always differed, and it always exited 0. Stream counts are
  now printed and not aligned. The exit status is 0 for no difference, 1 for
  a difference and 2 when sameness is not established: a damaged
  transcript, an explicit gap, or a stream present on one side only.
- A recorded puppet `stop` or `host-watchdog` event could not match its own
  replay, and `--rig gate:kernel=...` failed in the replay module's CLI.

To reproduce: `python3 -m unittest tests.test_transcript -v` (103 tests, no
emulator) and `python3 -m bench.robustness`. One live check on the QEMU gate:
an illegal instruction run in S-mode and a recording closed before its trap
arrived fails strict replay with `trap {"cause":2,...}` named, and the same
session recorded with the trap replays as matched. The M0 and M1 demos were
re-run under the new check and still replay without divergence (14 and 26
commands). Replaying 5,001 gate commands took about 11 s, of which the
per-command drains were 0.12 s. Replaying 2,001 puppet commands took 84 s,
of which the drains were 0.3 s.

Not verified: the lock on Windows, the 0.5 s window on a physical serial
port, and a real mid-session gate reboot. The reboot tests use a test double
with the gate rig's event plumbing.

The [contract guide](../../contracts/README.md) describes how to choose
a witness and how to resume an uncertain change.

## Correction, 16 December 2026

A later [review](../../REVIEW.md#2-make-effects-recoverable-by-a-different-worker)
found three defects in the code behind these trials. The recordings and
numbers above are unchanged and still verify.

- **The rehearsal receipts claimed a comparison the observer never made.**
  Both [game journals](continuity/game/corrected/mission.jsonl) say
  `EXEC 1 matched the registered bytes`. The observer passed the digest it
  was given to both sides of that readback. The comparison that did happen
  was upstream. The drive provider hashed the bytes DOS read before EXEC
  and started the observer only on a match, as the `EXEC requested` entry
  in each [intervention journal](continuity/game/corrected/interventions.jsonl)
  records. The offline verifier compares that entry with the result. So the
  identity in these two trials is supported, by a different record than the
  receipt names. The observer now takes the launch and its digest from that
  entry, compares it with the program it was started for, and records a
  different digest as a divergence without grading. With no entry the
  mission stays unknown.
- **Applying the revision already running started a new generation.** A
  generation that had failed could then pass on the same interval. No
  published trial does this. In all three service runs and both rehearsals
  every `applied` entry names a revision that differs from the one before.
  An unchanged readback now keeps the failure and the cursor. Identical
  bytes start a generation only when the readback names a new instance.
- **Reconstruction rejected a correct snapshot of the opening event.** No
  published verifier supplies one. It is now checked like any other.

A rehearsal rerun on the corrected observer gave the same two verdicts,
failed for the regression and met for the corrected build, with 139 and
137 screen samples. It is not published. The record service was also
rerun under two contracts. Its scripted worker never proposes the method
already in use, so no live run exercises the unchanged path. The
[tests](../../tests/test_continuity.py) do.
