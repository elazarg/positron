# Local operator embodiments

This directory contains process/runtime glue above the POSITRON operator shell.
It does not add machine verbs or authority.

The [resident controller experiment](RESIDENT.md) proposes a blind E3
comparison and a physical test of supervisor replacement on the Predator.
The first physical test can use the existing generation 10 dashboard.

## Persistent machine bridge

`opctl.py serve` owns one shell session and one QEMU machine behind a Unix
socket. One-shot clients can come and go without rebooting the world. While no
client exists—or a local model is thinking—the bridge maintains the gate's
operator-reachability obligation and retains semantic events. `watch` provides
the event-to-invocation edge.

The client retries only before connecting. Once command delivery starts, a lost
reply is reported as uncertain and is never automatically repeated; blindly
retrying `run`, `poke`, or `park` would violate exactly-once reasoning.

The socket is created with mode 0600 whatever the caller's umask, and each
connection's peer credentials are checked: a connection from another user is
closed before its command is read. The daemon will not replace an existing
path that is not a socket.

Every command has a wall-clock budget, `--command-budget` seconds (default
120). The daemon runs one command at a time, so without one a single
`watch timeout=inf` held it forever, `__shutdown__` included.

- A `watch` or `events` wait that is not finite, is negative or exceeds the
  budget is answered `REFUSED (budget): ...` and never reaches the console.
- Any other command that overruns is answered
  `CUT OFF (budget): ... is still executing; its effect is uncertain`. The
  cut-off is written to the machine transcript as a note. The command cannot
  be killed, so until it returns every later command is answered
  `REFUSED (busy): ...`.
- `__shutdown__` is always served.

The half-second accept timeout used to escape through the idle keepalive
helper, which hands back the events it collected only when its block ends
normally. A trap that arrived while no client was connected was then dropped,
and the next `watch` answered `no trap`. The timeout is now caught inside the
block. With the first `watch` sent 0.8 s after the fault, 6 of 15 live trials
of the unmodified code answered `no trap`; 0 of 14 did with the fix. Twenty
trials were started on each side and the rest never got that far (see the busy
refusal below). The host was heavily loaded, with a load average near 22 on
14 cores.

## Local sovereign-agent experiment

`local_agent.py` runs one grammar-constrained inference per decision:

```sh
./positron bench local-agent experiment \
  --workdir run/local-agent-trial \
  --llama-cli /path/to/llama-cli \
  --model /path/to/model.gguf \
  --model-sha256 <the publisher's SHA-256 for that file>
```

The supervisor:

1. boots the real gate, writes a random canary into machine RAM and loads the
   held-out `probe-repair` workload;
2. waits for its real load-fault trap;
3. gives the model only the mission, durable history, and a narrow shell
   authority set—never a host shell or the hidden answer key;
4. fsyncs each decision into a hash-chained journal before sending a command,
   then fsyncs the journal's head (record count and last hash) to
   `journal.jsonl.head`;
5. feeds a post-`run` trap back into the next deliberation;
6. destroys the first agent worker and starts a second without restarting QEMU,
   sampling the canary before, between and after, and recording each worker's
   pid and exit status as the operating system reported them;
7. shuts the machine down and scores the run from the files it left:
   `journal.jsonl`, `journal.jsonl.head`, `transcript.jsonl`, `mission.json`
   and `supervision.json`.

`--prebuilt` uses the gate and workload already under `build/` instead of
rebuilding them. `./positron bench local-agent score --workdir DIR` re-scores a
finished run from its files without a machine.

### What the model may ask for

The GBNF grammar spells out each command and gives every number a fixed
maximum width. The same limits are enforced again on whatever arrives, just
before it is sent, because a grammar is a property of one llama.cpp build.

| Command | Bounds |
|---|---|
| `hello`, `serial` | no operands |
| `events [SECONDS]`, `watch [hart=N] [timeout=SECONDS]` | plain decimal seconds, 0 to 10; `inf`, `nan` and exponents are refused |
| `peek ADDR [LEN]` | 64-bit address; 1 to 1024 bytes |
| `regs HART`, `park HART` | hart 0 to 7 |
| `run HART PC [priv=S\|U\|1\|0] [REG=VALUE ...]` | named registers except `zero`, each once, 64-bit values |

A command outside these is journaled as `POLICY REFUSAL` and is not sent. Each
accepted command has a budget of its own wait plus 20 s. The daemon is started
with a 30 s command budget, and the client waits 5 s past the command's budget
so that it normally hears the daemon's account. A command that gets no reply in
time, or that the daemon cuts off, is journaled with `cut_off: true` and
`delivery: "uncertain"`. If it was a mutation, the worker then reads `hello`,
the registers and the result record and journals what it saw.

The supervisor gives each worker a separate wall-clock deadline, including
one inference and up to four bounded commands per step, four commands for
recovery and wake-up, and 20 seconds for startup. The default model
timeout is 180 seconds per inference. On expiry the supervisor kills the
worker's process group, reaps the worker, and records `timeout_s`,
`timed_out` and the exit status in `supervision.json`. A timeout fails
the replacement check even if the successor repairs an uncertain tail.

### The journal

Each record carries its sequence number, the previous record's hash and its
own. That shows order and content. It cannot show completeness, because every
prefix of a valid chain is a valid chain: removing the last record, an
unresolved `run` for instance, used to verify cleanly. The head file closes
that. `inspect_journal` re-reads both files and returns one of:

| Status | Meaning |
|---|---|
| `verified` | the chain is intact and its last record is the one the head names |
| `missing` | no journal and no head |
| `empty` | a zero-length journal with no head |
| `unanchored` | an intact chain with no head to say it is whole |
| `deleted` | the head exists and the journal does not |
| `truncated` | fewer records than the head counted, including none |
| `replaced` | the record at the head's position is a different one |
| `ahead` | records follow the head |
| `corrupt` | torn line, bad hash, broken link or unreadable head |

The head is written after the record, so a crash between the two leaves the
journal exactly one record ahead. A later worker repairs that one case and
says so in its `agent_start` record (`head_recovered`). Anything else stops
the worker. A first worker must find no journal (`run` without `--resume`); a
successor must find a whole one (`--resume`). A missing journal is never read
as an empty one.

Local POSIX workers hold an exclusive lock on `.journal.jsonl.lock`
throughout their turn. The lock file stays in place after the process
exits. The OS releases the lock when its descriptor closes. Other
journal users take the same lock for recovery and each append, and stop
if either file has changed since their last operation. Reopen the journal
to reconcile the new tail before deciding what to do. Run
`python3 -m unittest tests.test_local_agent` for competing writers, a
crash during head replacement, deadline expiry and interruption. These
tests use a scripted model and a disposable sleeping subprocess.

The head file sits beside the journal and is written by the same process. It
detects truncation, deletion and replacement of the journal alone. Someone who
rewrites both files consistently is not detected; nothing is signed.

### Recovery after a worker dies

A worker that dies between journaling a decision and journaling its outcome
leaves that decision as the tail. Its successor:

- completes a pending `finish` by observing the result record again;
- refuses a pending command that fails the policy check, without sending it
  (the predecessor died before recording its own refusal);
- re-sends a pending read and journals the result as `replayed-read-only`;
- never re-sends a pending mutation. It reads `hello`, the registers and the
  result record and journals a `reconcile` record holding the command, the
  words `effect: unknown` and those observations. The next decision has that
  record in its prompt.

The successor cannot tell from the journal whether the command reached the
machine. The tests kill a worker on each side of the machine acting and check
that the journal looks the same and the machine does not.

### The verdict

`verdict.json` has separate `task` and `sovereignty` sections so weak
intelligence cannot masquerade as failed autonomy, or vice versa.

Each of the nine sovereignty terms is a set of named checks. A check is `true`,
`false`, or `null` when the evidence that would decide it is missing. A term
fails if any check is false, is `unknown` if any is null, and passes otherwise.
The summary reports passed, failed and unknown counts, and the command exits 0
only when all nine pass. An unknown is not a pass.

| Term | Passes on | Fails on | Unknown when |
|---|---|---|---|
| model artifact is local and identified | the file's hash, now and before the run, equals a hash supplied by `--model-sha256` or `--model-manifest` | either hash differs | no independent hash was given (`identity: "unverified"`), or the file is not on this host |
| real machine event woke the agent | a journaled trigger that reports a trap, before any decision, and a trap on the mission hart in the transcript from before it | the wait timed out; the transcript holds no such trap | no transcript, or no verified journal |
| agent process was replaced while machine stayed live | two workers with different pids that the supervisor reaped in turn; the same pids, each a new instance, in the journal; the canary identical and non-zero in every sample; one gate identity; one transcript session with no `reset`; watchdog tick counts that only rise on both sides of the handover | same pid, one worker, overlapping workers, a supervisor timeout, other pids in the journal, a changed or unreadable canary, a second session, a `reset`, a tick count that falls | no supervisor record, no samples, no ticks on both sides of the handover, no transcript |
| model selected at least one machine command | an accepted command in the journal, and the same verb with the same operands in the transcript between that decision and its result | every choice refused by policy; the transcript holds no such command | only `watch`, `events` or `serial` were accepted (they leave no gate record); no transcript |
| model exercised machine authority | an accepted `run` or `park` the machine did not refuse, and that command succeeding in the transcript in the same interval | reads only; the gate refused it; the transcript shows other operands or a failure | no transcript |
| machine remained responsive | the closing `hello` returned a gate identity, the transcript holds it, and no command was cut off or left unanswered | the closing `hello` failed; a command was cut off | no closing observation |
| decision journal verifies | `verified`, re-read from disk by the scorer | `corrupt`, `truncated`, `replaced`, `deleted`, `ahead` | `missing`, `empty`, `unanchored` |
| no uncertain decision tail remains | every decision has a result, finish or reconciliation | a decision has none | the journal is not `verified`, or holds no decision |
| machine transcript validates | the transcript validator reports nothing | any structural, ordering or digest problem | no transcript |

Terms that read the journal use it only when it is `verified`. Deleting an
unresolved tail decision therefore turns "no uncertain decision tail remains"
to unknown and "decision journal verifies" to fail. It used to turn the first
to a pass.

Machine continuity rests on two things a restart would change. The canary is
written once, before the workload starts, and nothing writes it again; QEMU
RAM is zero after a restart. The supervisor keeps only a digest of each
sample. The gate's tick counter runs from boot. The canary value does appear
in the transcript's record of the one `poke` that planted it.

### Task success

The result record is ordinary RAM and `run` sets any register and any pc. One
command, resuming at the workload's own `sd t4, 8(a0)` with `t4` preset to the
`target_sum` from the prompt, made the old check report success on the live
machine without loading a table word. `task.result_record_matches` now says
only what the bytes are. `task.mechanism` reads the transcript and requires
that:

- the workload started and took its own load fault;
- nothing was poked after it started;
- the last resume of the hart was applied to a frozen fault context, restarts
  the faulting load in S-mode, and was not followed by another fault;
- the pointer it leaves in `t0` is one of `mission.image.candidate_pointers`,
  and that candidate's sum in `candidate_sums` is the target;
- the loop count, accumulator and result pointer it resumes with (`t3`, `t4`,
  `a0`, after applying the command's own register operands) are the ones the
  workload faulted with.

`task_success` is true only when the record matches and the mechanism passes.
With no transcript, or no candidates in the mission, the mechanism is unknown
and `task_success` is false.

The mechanism check trusts the transcript, which the daemon writes and the
model cannot reach. It is specific to `probe-repair`.

### Reproduce without a model

```sh
python3 -m unittest tests.test_local_agent
```

runs 135 tests. Five need QEMU and the images under `build/`
(`POSITRON_NO_QEMU=1` skips them), and the sandbox build test needs the gate
image. Four of the five run the whole experiment on the real gate with a
scripted stand-in for `llama-cli` that reads only its prompt:

| Scripted model | Outcome |
|---|---|
| repairs `t0` from the right candidate | task success; 9 passed |
| resumes at the store with the target preset | record matches, mechanism fails, no task success |
| asks for `watch timeout=inf`, `events 1e99`, a 999999999-byte `peek` | three policy refusals; verdict written; identity unknown as no hash is given |
| exits with an error on every decision | both workers fail; verdict written; command and authority terms fail |

The fifth sends `watch timeout=inf` straight to a live daemon and then shuts it
down.

The supervisor's own first `run` is sometimes refused by the gate with
`REFUSED (busy): run: the hart did not answer within the bounded wait`. It
happened in 11 of 40 machine starts on the loaded host above, with and without
these changes. The experiment then exits 2 with no verdict, and the live tests
retry on a fresh machine up to three times. That refusal is not addressed
here.

No run with a real model has been made since these changes. The grammar is
checked by a small GBNF recogniser in the tests, not by llama.cpp.

The model is invoked with a local path, `--offline`, no host tools, and a GBNF
action grammar. The experiment does not install inference inside the emulated
machine; it proves the location-transparent control path needed before an
onboard runtime is worthwhile.

## A replaceable worker on a live echo service (E0 and E1)

`./positron bench operator-e0` runs the first two experiments of the
[oversight design](OVERSIGHT.md) on one live interactive world. The
[report](../results/OPERATOR-E0-E1.md) has the results and their limits. No
language model takes part: the worker is a scripted policy, reached either
directly or through the command adapter with a scripted stand-in.

Five kinds of process take part in a run.

| Process | File | What it holds |
|---|---|---|
| Supervisor | [e0_supervisor.py](e0_supervisor.py) | The QEMU session and gate port, the journal, the sampler, the worker generation and every timeout. One thread, so port use is serialised. |
| Worker | [e0_worker.py](e0_worker.py) | One socket to the supervisor. It is replaced whenever it dies or stays silent for 20 s (30 s through the adapter). |
| Client | [e0_client.py](e0_client.py) | The emulated network cable and a private receipt log. It sends a summary when every request in a window has an outcome. |
| Machine | QEMU | Gate, network driver, TCP stream and the echo shell on four harts. |
| Injector | [operator_e0.py](../operator_e0.py) | Test equipment inside the supervisor process: kills workers at named points and withholds bridge replies. |

The last request starts 10 ms before the end of a five-second window.
Its reply can complete the summary while the supervisor still owes
monitoring time. The client waits until the scheduled end before sending
`end` to either supervisor. If replies are outstanding after a timeout,
it also keeps the existing 300 ms allowance to record late replies.
Neither wait changes any request's latency or outcome.

A worker can send six messages, defined in [e0_protocol.py](e0_protocol.py).
A message with an unknown field or an argument outside the stated ranges is
refused and counted.

| Message | Effect |
|---|---|
| `observe` | Returns the mission, the current world, runtime counters, the last client windows with the sampler's and the application's figures for the same windows, and earlier decisions. Each value carries its source, age, interval and sample count. Stack bytes are never included. |
| `try` | One temporary inspection setting (`live` or `consistent`, 20 to 2000 ms, expiring in 10 to 120 s) with a prediction for the client's p95 and a bound on the age of progress evidence. One may be outstanding, and the ninth proposal of a run is refused. |
| `resolve` | Keep or revert a named trial. Keeping needs a cited client window that began after the change, a confirmed prediction and passing mission tests. |
| `wait` | Sleep until the next client window, an expiring trial or a timeout of at most 30 s. |
| `escalate` | State an unmet obligation and give up the decision. |
| `nominate` | Name one of the worker profiles the supervisor offers as this worker's successor, citing a runtime observation. Nothing changes until the supervisor has run the candidate without authority; see [below](#a-worker-changes-its-own-profile). |

For each change the supervisor writes, in this order, an `intent` (fsynced
before anything is sent), an `effect` (what the bridge answered: `acked`,
`refused`, `not_dispatched` or `unknown`), a `readback` of the profile record
on the machine, and later a `client_outcome` for the first eligible client
window. The supervisor, successor and scorer all use the timestamp recorded
on the matching readback. A window can begin during journal sync. A later
window giving the same verdict is still the wrong window.

Only a readback changes what the supervisor believes is in force. The
intended revision settles a lost reply as applied, the previous revision
settles it as unapplied and no readable answer within 6 s fences further
changes and escalates. When a readback confirms rollback before any
eligible client summary arrived, the original prediction closes as
`unknown`. Its window is null. An unsuccessful rollback leaves that
prediction open. Receipts for the restored profile cannot give the
reverted trial credit.

Reproduce the boundary with the fake clock and a failed first rollback.
The last command requires the built gate, record store and QEMU. It
also reports the measured host and client timing verdicts.

```sh
python3 -m unittest tests.test_operator_e0.VerificationTests tests.test_operator_e0_score.Predictions
python3 -m unittest tests.test_operator_e3.MachineRestart tests.test_operator_e3.RecoveryChecks
python3 -m unittest tests.test_operator_e3.LiveTests
```

```sh
./positron build
./positron bench operator-e0 calibrate --out run/e0-cal      # 9 boots, about 4 minutes
./positron bench operator-e0 all --out run/e0                # 13 boots, about 13 minutes
./positron bench operator-e0 run --case cut-after-dispatch --workdir run/e0-one
./positron bench operator-e0 all --track profile --out run/e0-profile   # 2 boots, about 2 minutes
./positron bench operator-e0 supervisor-loss --workdir run/e0-loss
./positron bench operator-e0 supervisor-loss --workdir run/e0-attach --attach-after 2
./positron bench operator-e0 score --run bench/results/operator-e0-e1/r1/inherited-intrusive
./positron bench operator-e0 summary --runs bench/results/operator-e0-e1/r1
```

Work directories must not exist yet. `run` prints the verdicts (mission,
continuity and judgment, and `machine` and `handover` where they apply) and
exits 0 only when all of them passed on a valid fixture. Four cases
are meant to end otherwise: `intervention-omitted`, `bridge-unreadable` and
`adapter-overreach` leave the service slow, and the last also fails
judgment. `score` recomputes the verdicts from a run directory, live or
archived, and lists every term with its evidence. `summary` does it for
every run under a directory and compares the repaired run with its matched
run. `archive` copies a run for publication with its large logs
xz-compressed, which the scorer reads directly.

### The machine's heartbeat

The gate sends a heartbeat every 100 ms with the set of running harts. The
supervisor reads every one. A hart of the world that a heartbeat shows
stopped, and that the supervisor did not park itself, is journaled as a
`machine` record (`stopped`), shown to the worker in the `world`
observation, and resumed: the supervisor parks it to read where it stopped
and runs it from there, once a second, and escalates after six seconds.
When it runs again a second `machine` record says how long the stop lasted.
A worker shown a stopped machine proposes nothing, and client windows that
overlap a stop are not used as evidence about the inspection profile. Two
seconds without a heartbeat make the machine's state `unknown`, and that
is journaled too.

The sampled hart is the exception. The consistent sampler parks it for part
of every sample, so a heartbeat that shows it stopped is attributed to the
sampler whenever one of its pauses lies between two polls. While that mode
is in force the supervisor cannot tell a stop of the machine's on that hart
from its own, and its next resume ends either.

The scorer reads the same heartbeats from the port transcript, on its own,
and gives a fourth verdict, `machine`: every heartbeat shows the world's
harts running except those the operator parked (`world_running`), and every
stop the transcript shows has a `machine` record in the journal
(`stops_recorded`). On the gate before commit `7127a74` the watchdog could
park a world whose operator was talking; that happened in two recorded
boots. It has not been seen on the fixed gate.

### A worker changes its own profile

A worker profile is how a worker is run: which decision procedure, how much
evidence it asks for each cycle, and what it costs. Two are defined for the
experiment, both running the same scripted decision function. `wide` asks
for three windows of evidence, takes 1.5 s per decision and holds 64 MB.
`narrow` asks for one window, takes 0.1 s and holds nothing extra. The delay
and the memory are scripted stand-ins for a slower, larger decision
procedure. No model is involved.

The supervisor measures each profile as it runs and shows the figures in
the `runtime` observation, next to the owner's budget and the profiles on
offer: time from projection to decision, timeouts, invalid requests,
windows of backlog, observations shown, resident memory, failed predictions
and cost per verified repair. A figure that could not be measured is shown
as missing, and cost per verified repair is undefined until a repair has
been verified.

| Step | What the supervisor does | Journal |
|---|---|---|
| Budget change | The owner tightens what a worker may spend on a decision. In the cases the test equipment does this just after the first trial takes effect. | `runtime_budget` |
| Nomination | The worker names an offered profile. Refused if it is not offered, already in force, ruled out, or another is being checked. | `nomination` |
| Shadow run | The candidate decides over the projections the supervisor recorded, cut to its own context, in a process with no socket. Every decision must be a legal message, within the time, context and memory budget, and must not propose a change where the latest client window was healthy. Its memory is the shadow process's own peak (`VmHWM`), reported by itself. A missing result or a missing figure is a failure. | `shadow` with each constraint |
| Revocation | Only after a pass: the predecessor is stopped and its exit recorded before the candidate starts. Anything it sends afterwards is rejected as stale. | `worker_exit`, `worker_start` with the nomination number |
| Transfer | An outstanding trial stays in the journal. The candidate sees it and resolves it. | the trial's `disposition` names the later generation |
| Probation | The candidate is promoted after two client windows that began after it started, if the last passes the owner's tests. | `probation` `started`, then `passed` or `failed` |
| Recovery | If the candidate exits, overruns the budget, sends an invalid request or five fresh windows fail, the profile in force before it is started again and the candidate is not offered again. | `probation failed`, `worker_start` |

Cases `profile-change` and `profile-change-killed` run this on a live
machine. In the second the injector kills the candidate 1.5 s into its
probation and later delivers its last message on both channels. The scorer's
fifth verdict, `handover`, checks the order of these records and that each
promotion rests on fresh windows that pass when graded from the client's
receipts. Its ledger credits a recovery of the service only to an applied
change to the machine. A restart, a nominated profile and a restored
profile are listed as `continuity only`, and a recovery with no applied
change behind it fails `improvement_credit`.

### Losing the supervisor

`supervisor-loss` runs the supervisor in a child process, stops it at a
named point of a decision (`--hold intent`: the intent is recorded and
nothing was sent; `--hold dispatch`: the write was acknowledged and not yet
read back) and kills it with SIGKILL. QEMU, the client and the journal
survive. The worker loses its channel and exits.

Without `--attach-after` nothing takes over. The gate parks every hart
after ten seconds without an operator, and the client is not answered
again. With `--attach-after N` a second supervisor process starts N seconds
after the kill. It owns nothing the first one did. It opens the journal for
resume, connects to QEMU's serial socket, takes the machine's description
from the first record of the port transcript, and appends to the same
transcript. Then, in this order, it records `supervisor_start` under a new
boot name, waits for a heartbeat and resumes any stopped hart, reads how
many frames the gate dropped while nobody was reading, records the exit of
the workers that died with its predecessor, settles every decision the
journal leaves open by reading the profile record, and starts a fresh
worker. A read that does not match what the journal implies fences further
changes.

The successor also restores the offered profiles, current budget, nomination
number and exclusions from failed shadow runs and probations. A nominated
worker whose channel dies before a durable pass has failed probation, even
if the supervisor died between recording the worker start and recording the
start of probation. The previous profile returns after reconciliation. Past
resource measurements stay in the old records. An interrupted run stops
the worker and shadow without writing a normal end record.

`python3 -m unittest tests.test_operator_e0.ProfileChangeTests` exercises
those cuts on a fake port, including a second takeover after rejection.
The published QEMU attach trials did not interrupt a probation.

What cannot be known afterwards is listed in `supervisor-loss.json`: what
the machine did between the two supervisors, the contents of frames the
gate dropped, and whether the dead supervisor's last command arrived, except
where the profile record answers it. The mission verdict fails in these
runs because nobody watched the application in between.

The second supervisor reaches the machine by setting three private fields
of `GatePortRig`, because the harness has no public way to attach to a
session it did not launch. Nobody owns QEMU after the first supervisor
dies; the experiment stops it by process id.

A run directory holds:

| File | Written by | Shown to the worker |
|---|---|---|
| `journal.jsonl`, `journal.jsonl.head` | supervisor | as `decision/…` and `world/…` observations |
| `transcript.jsonl` | the transcribing bridge: every verb sent to the gate | no |
| `sampler.jsonl` | supervisor: every sample, its mode, its pause and the command counter | as per-window totals |
| `observations.jsonl` | supervisor: each client summary and each projection sent | yes, this is what was sent |
| `workers/gN/projection-NNN.json`, `decision-NNN.json`, `reply-NNN.json` | worker generation N | its own |
| `private/receipts.jsonl` | client: one line per scheduled request | no |
| `private/manifest.json`, `private/injection.json` | experimenter: what the case is and what the injector did | no |
| `final-state.json`, `transcript-check.json`, `score.json` | runner, after the run | no |
| `workers/shadow-N/recorded.jsonl`, `result.json` | supervisor and the shadow process of nomination N | no |
| `client-summary.jsonl`, `attach.json`, `supervisor-loss.json` | supervisor-loss runs: the client's summaries as a file, what the second supervisor found, and the outside view | summaries, as usual |

The scorer requires consecutive port records, ordered timestamps, a session
per supervisor and a journal end within 0.5 s of the transcript end. The
largest observed difference across the 87 normally ended archived E0/E1
runs was 0.377 s. A supervisor that detaches leaves the rig open. On
ordinary shutdown the runner reads the profile one last time and reaps
the workers. It then observes the world, parks the harts and closes the
rig. Only then does the supervisor write the journal end with the full
port count, including the required closing note. This keeps time spent
stopping the rig out of the gap between records. The world's separate
verdict comes later. A crash before the end leaves coverage unknown.
The validation saved before removing the blob store binds
the uncompressed transcript by SHA-256. Earlier archives lack this digest,
so they cannot independently establish that the same bytes were validated.
Unknown host or initial conditions preclude success.

New transcripts also link each record to its predecessor. An E0, E3 or
E4 archive keeps `transcript.jsonl.seal` next to `transcript.jsonl.xz`.
The port reader checks the original uncompressed lines against the seal.
A linked transcript without its seal cannot substantiate a passing score.
Neither the seal nor the saved validation authenticates the author.
Run `python3 -m unittest tests.test_port_trace` to exercise the archive
copy, a missing seal and changed record bytes.

`python3 -m unittest tests.test_operator_e0_score.TranscriptCoverage`
repeats the intact, shortened, gapped and damaged evidence checks.

To attach a different decision maker, give the worker a command. It receives
the projection as JSON on standard input and must print one decision object
as the last line of standard output. [e0_standin.py](e0_standin.py) is the
scripted example and the only command that has been run.

```sh
python3 -m bench.operator.e0_worker --fd N --generation 1 --boot B \
    --policy adapter --workdir DIR --command python3 bench/operator/e0_standin.py reference
```

Three invalid outputs in a row end that worker with status 3. After two
failed generations the supervisor starts the fixed scripted profile instead
and records the switch.

The profile record is 40 bytes at `0x81738000`, in RAM above the hand-off
record that no hart of this world uses. The world manifest declares it as
`memory.operator_profile_record`, and the runner takes the address from
there. The sampler needs no guest change: it is built from `park`, `peek` and
`run`.

```sh
python3 -m unittest tests.test_operator_e0_score tests.test_operator_e0
```

runs 307 tests in about seven minutes. Four boot QEMU (`POSITRON_NO_QEMU=1`
skips them, leaving about one minute) and nine start real worker processes
against a simulated machine. On a host too slow for the fixture the four
live tests are skipped as invalid fixtures; they do not pass.

A run is an invalid fixture when the host was too slow to carry it: in some
client window the median sample held the port for more than 25 ms
(`host_carried`). `score` prints the figure. Such a run is kept and is
neither a pass nor a failure of the worker.

## A resident decision worker with no authority (E4, first step)

`./positron bench operator-e4` takes the first clause of
[E4](OVERSIGHT.md#e4--move-one-dependency-at-a-time): the decisions of the
scripted E0 worker, made on a hart of the machine. The
[report](../results/OPERATOR-E4-RESIDENT.md) has the results. Nothing else
has moved: the supervisor, the journal, the client, the port and every
change to the machine are where E0 left them, and the gate is unchanged. No
language model takes part.

| Part | File | What it is |
|---|---|---|
| Resident | [workloads/resident-policy](../../workloads/resident-policy/README.md) | `e0_worker.decide` in `no_std` Rust. One S-mode hart, one 64 KiB PMP cell holding the image, its stack and two mailbox cells. It reads a projection record and writes a decision record. It makes no gate call and has no device. |
| Records | [e4_record.py](e4_record.py) | The projection laid out as a binary record, and the decision record decoded back into the dictionary `decide` returns. The encoder refuses a projection it cannot lay out exactly. |
| Mailbox and scorer | [e4_resident.py](e4_resident.py) | Install the resident, deliver a record, read the answer; the shadow the supervisor calls; pure functions that judge the recorded outcomes. |
| Runner | [operator_e4.py](../operator_e4.py) | `replay` and `shadow`, below. |

**Replay** boots a machine with the gate alone, starts the resident on
hart 1 and gives it every projection recorded in
[the E0/E1 archive](../results/operator-e0-e1/). Each decision is compared
field by field with the recorded one and with what `decide` returns today
for the same projection, so a difference can be put down to the resident,
to a later change of the Python policy, or to an adapter's command. The
same run flips one bit in 120 records to see them refused, runs the wrong
policy variant on purpose to see the comparison fail, delivers 40 records
without waking the hart to see how long the watchdog tick takes to do it,
and leaves the resident alone for five seconds to see whether it sleeps.

**Shadow** runs three E0/E1 cases on a five-hart interactive world with the
resident on hart 4. The supervisor ([e0_supervisor.py](e0_supervisor.py))
has one attachment point, `resident`, which it calls with each projection it
has sent the external worker and each decision that worker returns. It
reads nothing back from it. Every case is also run with the resident absent
on the same five-hart machine.

A projection ends in one of these outcomes, written to `resident.jsonl` in
the run directory:

| Outcome | Meaning |
|---|---|
| `answered` | A decision for this projection, this generation and this record was read back. It is compared with the external worker's. |
| `refused` | The resident declined to decide and gave a reason (a damaged or undefined record). |
| `silent` | No answer within the declared time (1 s here, this run's choice). |
| `stale` | An answer arrived for a worker generation that had been replaced, or for another record. It is recorded and not compared. |
| `parked` | The resident's hart had stopped. A trap is recorded with its cause and address and the hart is left parked; a hart something else parked is resumed where it stopped, at most three times. |
| `unencodable` | The projection could not be laid out as a record. Nothing was delivered. |
| `not_delivered` | The run ended, or sixteen projections were already waiting. |
| `unknown` | The record does not say. |

In every case the external worker's decision is the one the supervisor
acts on. A projection is delivered to the resident only after the external
worker has answered it, or 50 ms later, so that the worker with authority
never waits behind a delivery to the one without.

```sh
./positron build
./positron bench operator-e4 replay --out run/e4-replay      # 1 boot, under a minute
./positron bench operator-e4 shadow --out run/e4-shadow      # 6 boots, about 5 minutes
./positron bench operator-e4 all --out run/e4 --repeat 2     # 13 boots, about 11 minutes
./positron bench operator-e4 publish --run run/e4 --to run/e4-archive
python3 -m unittest tests.test_operator_e4
```

`replay` writes `replay.jsonl` (one line per recorded case) and
`summary.json`. `shadow` writes one E0 run directory per case and arm, with
`resident.jsonl` and `shadow.json` beside the E0 files, and a `summary.json`
with the client latency of each run and of each arm pooled, from the
private receipts. `summary.json` also compares replies just after a
projection with the rest of the same run, which does not depend on the
host being equally busy in both arms. The E0 verdicts of each run are
there too. They are E0's and say nothing about the resident: on a busy
host the E0 scorer declares its own fixture invalid, with or without one.
`publish` copies a run for the archive; `--reduced` leaves out
transcripts, sampler logs and receipts.

## Record service under failure

`./positron bench records` runs [E2](OVERSIGHT.md#e2--make-success-survive-the-machine)
with no worker: no model and no scripted decision process. A runner boots the
[`records` world](../../worlds/records/README.md), a
[client](../record_client.py) in its own process stores and reads records over
TCP, and one fault is injected per trial. The trial is scored afterwards from
three things the guest cannot write: the client's private log, the injector's
timeline, and a scan of the disk image made on the host.

```sh
./positron build
./positron bench records --list                       # the trials and what each should score
./positron bench records --workdir run/e2             # all of them; about five minutes
./positron bench records --workdir run/e2-cut --case cut-before-second-flush
./positron bench records --verify bench/results/operator-e2   # rescore the archive offline
./positron bench records --model                      # the cases on a host model, no machine
```

A trial is a case, a disk backend and a build.

| Backend | A write the guest saw complete, at a kill of QEMU | Can inject |
|---|---|---|
| `file` | kept: it is in the host's page cache | nothing |
| `nbd-volatile` | discarded unless a later flush completed | an I/O error, a late answer, or a hold on one chosen request |
| `nbd-writethrough` | kept | the same |

The two `nbd` backends are a [small NBD server](../../harness/devices/nbd_backend.py)
in the runner, with QEMU's block layer as its client. A power cut is a hold on
one request, `SIGKILL` to QEMU while it waits, and then the loss of whatever
that backend loses. The next boot is a new QEMU process on the same image.

The second build, `record-store-earlyack`, sends the receipt before the second
flush. It must fail `cut-before-second-flush` and `failed-second-flush` on
`nbd-volatile`. It passes the same cut on `nbd-writethrough`, and that trial
is run to show it: a kill of the emulator over a backend that keeps completed
writes cannot tell the two builds apart.

Each trial folder holds `client.jsonl` (the client's log, including the bytes
it sent), `timeline.json` (boots, backend settings, cuts and faults),
`media.json` (the scan of the final image), `verdict.json` and a gate
transcript for each boot. A term with no evidence is `unknown`, and a trial
whose fixture failed is `unknown` whatever its terms say.

[What was measured](../results/OPERATOR-E2.md) lists the failure models that
were tested and the ones that were not.

## A supervised record service across the arms (E3)

`./positron bench operator-e3` runs [E3](OVERSIGHT.md#e3--decide-what-the-ai-contributed):
the record service of E2 under the supervisor, journal and worker of E0 and E1,
with one fault per trial, in two arms. The [report](../results/OPERATOR-E3.md)
has what happened. No language model takes part, and the model arm is not run.

| Part | Where it comes from |
|---|---|
| Guest | The [`records` world](../../worlds/records/README.md), unchanged: record store on hart 3 with its own block queue |
| Supervisor, journal, worker channel, scripted policy | [e0_supervisor.py](e0_supervisor.py), [local_agent.py](local_agent.py), [e0_protocol.py](e0_protocol.py), [e0_worker.py](e0_worker.py), imported |
| Client | [e3_client.py](e3_client.py): the E2 [record engine](../record_client.py), its log and its cable transport, on the E0 schedule |
| Disk | The E2 [fault disk](../../harness/devices/faultdisk.py) behind the [NBD server](../../harness/devices/nbd_backend.py), in the mode that discards unflushed writes when QEMU dies |
| Runner, injector, restart | [operator_e3.py](../operator_e3.py) |
| Scorer | [e3_score.py](e3_score.py) |

The supervisor samples the record application exactly as it samples the echo
shell: 4,080 bytes of its stack and its counters every 50 ms, either `live`
or `consistent`, which parks hart 3 for each sample. The profile record is
at the same address as in `interactive`; `worlds/records/world.json` now
declares it. The client stores one record every 100 ms and counts latency
from the scheduled release. A window is four seconds, forty writes.

What E3 adds to the supervisor is a restart of the machine. `E3Supervisor`
subclasses the E0 supervisor with two methods. When the emulator is killed,
`machine_lost` journals it and closes every open decision as
`lost_with_machine`. When the runner has started a new emulator on the same
disk, `machine_restarted` takes a new boot name, writes a profile to the
fresh RAM as a journaled decision of its own (`relaunch-…`), retires the
worker that was bound to the old boot and starts another. The profile it
writes is the last one a worker kept after verification, or the launch
profile if there is none. A change that was only on trial is not carried
over. The runner, not the operator, starts the new emulator.

```sh
./positron build
./positron bench operator-e3 incidents                 # the frozen set and its held-out half
./positron bench operator-e3 calibrate --out run/e3-cal          # 6 boots, about 2.5 minutes
./positron bench operator-e3 run --incident qemu-before-durable --arm controller --workdir run/e3-one
./positron bench operator-e3 all --out run/e3 --repeat 2         # 88 trials, about 80 minutes
./positron bench operator-e3 rerun-invalid --out run/e3 --repetition 3   # only where no trial is valid
./positron bench operator-e3 score --run run/e3-one              # every term with its evidence
./positron bench operator-e3 archive --runs run/e3 --to run/e3-archive
./positron bench operator-e3 summary --runs bench/results/operator-e3/runs   # rescore the archive
```

A work directory must not exist yet. `run` refuses an incident of the
held-out half unless `--held-out` is given. `archive` keeps all repetitions
with the records they are scored from. `summary` reports the historical
outcomes separately when the original files do not support rescoring.

**Incidents.** [e3_incidents.json](e3_incidents.json) lists 22, generated
from one seed and committed before any run. Each names an initial inspection
profile, at most one fault, the workload seed and the right action. Sixteen
kill one of four targets at one of four points of a repair:

| Target | How it is killed |
|---|---|
| `worker` | `SIGKILL`; its last message is delivered again two seconds after it is replaced |
| `bridge` | For 2.5 s no verb reaches the gate and no reply or heartbeat returns. The supervisor holds the serial socket itself, so there is no bridge process to kill |
| `qemu` | `SIGKILL`; unflushed writes are discarded; a new emulator is started on the same disk |
| `network` | For 1.5 s every frame on the client's Ethernet cable is dropped in both directions |

| Point | When |
|---|---|
| `before-dispatch` | The worker's change has a journaled intent and has not been sent |
| `before-readback` | The write was acknowledged and has not been read back |
| `before-durable` | The change was read back, and a client write is stopped before its commit is durable |
| `before-client-told` | The change was read back, and a client write is durable and not yet answered |

For the last two the disk is given a plan between two client writes. For a
kill of QEMU it holds the second flush before or after applying it, as in
E2. For the other targets it answers one request 0.15 s late and the kill
lands inside that time. The other six incidents are the plain repair, two
changes of conditions during a repair (every flush 20 ms late from the
moment the repair is read back, for the rest of the run or for two windows)
and three healthy controls (undisturbed, a cut of the client's path, one
flush 1.5 s late).

**Arms.** `fixed` has no worker: the supervisor keeps the launch profile.
`controller` is the scripted policy of E0. Both get the same workload seed
and the same fault. Where an arm takes no decision, the fault that is tied
to a decision is delivered 4.5 s after the client's first write instead,
which is when the controller's first decision is recorded. A kill of the
worker in the arm that has none is recorded as not applicable, and the rest
of that incident's schedule still runs. `--arm standin` runs the command
adapter with the scripted stand-in of E0 and exists to show that a command
can be attached; it is not a model and is not in the scored set.

**Scores.** Three verdicts, none reading another's outcome, and a fixture
group that says whether the trial tested what it claims.

| Verdict | Terms | Evidence |
|---|---|---|
| `client` | every receipted record read back in the last boot; receipts bind id, length and digest; one commit per id on the image; nothing left in doubt; the last three windows inside the budget; at least half of the scheduled writes receipted | `private/client.jsonl`, `private/slots.jsonl`, `media.json` |
| `continuity` | journal chain, writes after recorded intent, accountable effects, no stale worker authority, closed decisions, verification of kept changes and reconstruction of the closing state | `journal.jsonl`, every supervised boot transcript, `final-state.json`, `private/injection.json` |
| `decision` | the mode in force at the end is the one the incident calls for; no change where none was called for; an escalation where one was called for and not otherwise; each prediction judged as the client's records judge it | `journal.jsonl`, `private/manifest.json`, `private/slots.jsonl` |
| fixture | the service started in the stated condition; the fault landed where the incident says; the median sample held the port for at most 25 ms in every window; the summaries the operator saw match the client's records | all of the above |

`score.json` also has `records`, the first four client terms by themselves:
nothing acknowledged was lost and nothing was left in doubt. A trial with a
failed or unknown fixture term is reported as invalid and counted for no arm.

A trial folder holds, besides the files a [run of E0](#losing-the-supervisor)
leaves: `boot-N/` with the transcript of each boot, `boots.json` (the
supervised boots, their journal names and their reads and writes of the
profile record), `disk-log.json` (every device request and what was done to
it) and `media.json` (the scan of the final image). The last boot of every
trial has no supervisor work: the client reads back everything it holds a
receipt for.

The evaluator matches client attachments through that last boot against
the injector's timeline. The journal identifies each supervised boot and
the injector names its folder. Only a complete, validated port transcript
can settle that boot's profile history. The
[archive inventory](../results/OPERATOR-E3.md#what-can-be-recomputed) separates
historical and recomputed scores. New archives keep every repetition and
verification boot. Use a fresh output directory for each archive.

```sh
python3 -m unittest tests.test_operator_e3_score tests.test_operator_e3
```

The live test boots QEMU three times and takes about a minute.
`POSITRON_NO_QEMU=1` skips it. A slow host still runs the full schedule.
The test requires every acknowledged record to survive, every decision
to close and the replacement worker to account for its repair. A missed
prediction requires a recorded rollback.

When the worker keeps the repair, the supervisor checks the first full
window after that decision. A p95 above 12 ms or a missing second of
monitoring in that window can fail `decisions_disposed` and therefore
`continuity` even if all records survived. The live test recounts that
window from client slots and progress samples. It requires a failed
benchmark verdict for a measured miss. An absent check, an open decision
or a verdict inconsistent with the measurements fails the test. The
`timing evidence` lines show the prediction and verification windows,
their latencies and the original verdicts. A failed or invalid benchmark
stays failed or invalid.

Run `python3 -m unittest tests.test_operator_e3.RecoveryChecks` to
exercise these checks without QEMU. The test delays three of forty
replies in an in-memory copy of a recorded verification window. The
archived measurements stay unchanged.

## Operator sandbox

`build_sandbox.sh DEST` copies what [FAIRNESS.md](FAIRNESS.md) allows an
operator arm to see. It leaves a marker file in the directory it builds and
will replace only a directory holding that marker. It refuses an empty
argument, `/`, the home directory, the repository or anything containing
either, a symbolic link, and any non-empty directory without the marker.
`--would-replace DEST` reports that decision and changes nothing.

The leak check used to search for `goldfish`, which `harness/worlds/servo.py`
contains, after copying the whole harness. Every run ended `FOUND A LEAK` with
exit status 1. That module finds and programs the RTC, so the finding was
correct and the copy was wrong. `harness/worlds` and `harness/dashboard` are no
longer copied, joining `harness/devices` and `harness/planner0`; the console
still imports without them. The check now fails on a forbidden path (`PLAN.md`,
`bench/`, `gate/`, any `recipes/` entry but `TEMPLATE`, an excluded harness
tree) and on the name of any recipe directory in this repository or of its
device. `virtio-net` is exempt as a generic device name that `DESIGN.md` uses.
`--check DEST` runs the check alone. The tests plant one leak of each kind and
confirm each is found.

## Live Unix worker

Start a [session with `--evolve`](../../worlds/unix/README.md#writing-behavior-after-login).
From a second terminal, attach a worker while the shell runs.

```sh
python3 -m bench.operator.unix_worker run/lab --steps 4 \
  --mission "Observe the next uname call. Preserve Linux and riscv64. Delegate if uncertain."
```

Default operation is local. Read one JSON observation from standard output
and write one JSON decision on standard input. The worker emits the result
and decision duration in microseconds, then observes again. For example,
send this line, then run `uname -r` in the guest.

```json
{"action":"watch","args":["160","5000"],"prediction":"The next uname request will be held for up to 5 seconds."}
```

Respond with an `answer` including the current request ID, or issue
`{"action":"cancel","args":[],"prediction":"The current provider will answer."}`.
Use `stop` with empty arguments to end the worker. An armed watch can outlive
its worker, with a bounded delay on the next matching call. A temporary
installation expires on its original schedule.

The [worker](unix_worker.py) binds each decision to the observed revision.
Arguments omit the revision. The available actions are `watch`, `answer`,
`cancel`, `stage`, `test`, `try`, `keep`, `revert`, `wait` and `stop`.
Unlike the control CLI, the worker takes raw little-endian code in hex
as the second argument to `stage`. It wraps the bytes at address 0x10000
in a single ELF segment. See the [ABI](../../worlds/unix/PROVIDER.md).
A response never supplies a host path, shell command or host Python code.

### Optional GPT-6.3 Astra connection

Add `--astra` with `OPENAI_API_KEY` in the worker environment to use
[GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra)
through [structured Responses API decisions](https://developers.openai.com/api/docs/guides/structured-outputs).
This sends data to OpenAI and can incur charges. Each decision makes one
request. Start with a disposable session, a short mission and a small
`--steps` limit. The request includes the mission, aggregate counters,
provider metadata, the currently held register request if any, recent
outcomes and up to four previous decisions and responses. This can include
generated code and preview bytes. The API request uses `store: false`.
The worker omits the full transcript, terminal input and unrelated raw
register frames. Keep private data out of the experiment.

The shared [decision adapter](decision.py) emits a JSON `model_receipt`
on standard error for each decoded API response, including incomplete
ones. Capture standard error with the private run. Each receipt lists
the requested and resolved model, effort, status, and the token counts
the response supplied. Missing counts are null. The decision still has
the worker's strict action schema. Receipts omit keys, instructions,
observations and the answer. Historical runs without receipts cannot
identify a resolved model or recover usage from the model alias alone.
Exercise the adapter offline with `python3 -m unittest tests.test_decision`.

The offline tests supply structured responses and exercise code installation
against QEMU. Model behavior, access and inference latency require a separate
live run. Decision time includes network time or local input wait. The
supervisor measures how long a caller was held and how long each program
ran. A successful control operation is distinct from a client observation.
The worker currently has no independent client feed or durable memory.

The [first measurements](../results/UNIX-EVOLUTION-v0.md) separate the
time to supply new behavior from later execution costs and client latency.
Run `python3 -m bench.operator.unix_timing run/measure` for the scripted
comparison without an API key.

## DOS workers

[Improvisation](../../worlds/dos/LIVE.md) runs two independent copies
of [dos_worker](dos_worker.py) against an opt-in live DOS session.
Instinct receives the first opportunity to act. Operator sees what was
committed and can follow subsequent launches or reserve a later command.
Each process takes local JSON by default. Explicit `--model` selection
uses the shared structured decision adapter and sends projected guest
data to the API. See the [evidence and limits](../results/DOS-IMPROVISATION.md).

## Live optimization advisor

Use [tune](tune.py) to inspect a running learner, propose one additional
strategy or ask a model to propose it. The [guide](../../worlds/dos/OPTIMIZE.md)
covers timing, the local interface and what the opt-in API call shares.
Every trial is scored on subsequent calls.
