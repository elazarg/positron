# Combined implementation review

This is a historical review. For current work see the [plan](PLAN.md#immediate-work),
[test coverage](GUIDE.md#test-coverage) and [recovery checks](bench/RELIABILITY.md).

## Project review, 17 December 2026

**Recommendation.** Make the next demonstration an ordinary task that
survives the loss of the ThinkPad. Keep an edit open on the Predator,
interrupt the host during an update, and have a fresh controller show
what completed and what remains unknown. The user should keep their text,
cursor and selection. This exercises the [laptop goal](gate/x86/ROADMAP.md)
and the [operator model](DESIGN.md#6-effects-ownership-and-irreversibility)
without requiring another device driver.

### Findings in priority order

1. **A replacement can lose the last device result.** The
   [host trial](bench/wifi_load.py) keeps observations in memory until
   the command returns. An interrupted send [already lost its report](bench/WIFI.md#a-refused-write-to-the-command-page).
   At `b55fb41` even a failed dashboard read after successful shutdown
   could discard the reply. The fix in `8fc3376` keeps completed fields
   through those final checks. Process loss remains open. The existing
   [dashboard supervisor](bench/operator/dashboard.py) has a journal for
   a single edit. Reuse that approach for the operation's identity and
   last confirmed step. Test with a fake device first. Stop the host
   between an effect and its receipt, restart it and read back the result.
   If the effect remains unknown, keep the operation paused. A successful
   reconnect alone cannot decide that outcome.

2. **The screen cannot yet explain a change during a trial.** In the
   [first control with a writable command page](bench/results/x86-touch/wifi-command-physical.json),
   the queue test passed and `view_selection_and_mouse_preserved` was
   false. [The comparison](bench/predator_inventory.py) combines frame
   and edit counts, view, pin, hold and mouse phase. A counter change
   alone can cause the result. The record cannot establish whether
   anything visible moved. Report the names of changed fields separately
   from the device verdict. Exercise a counter-only edit, an intentional
   local selection and an unexpected lost pin. The [progress protocol](protocols/progress.md)
   also leaves the last report visible after the writer disappears.
   Test whether someone at the screen can tell when it was last verified.

3. **The model comparison misses the decision to start a repair.**
   In [E3](bench/results/OPERATOR-E3.md#result-on-the-revised-supervisor)
   all 275 model calls returned WAIT. The 45 degraded model trials never
   triggered their intended faults. All ten comparable triples were
   healthy. Keep the scripted worker as the reference. Time the initial
   disturbance independently of the decision, score whether a repair
   starts by a deadline, then score recovery after an attempted change
   separately. This preserves the value of waiting on healthy controls.

4. **Local speed and code size have different boundaries from service
   performance.** Both 69 µs replies were local four-byte reads. The
   [physical link](bench/WIFI.md#the-first-command) still uses Bluetooth.
   The [service comparison](bench/results/SPECIALIZATION-v1.md) found
   lower latency but 12.79 times the host CPU per request at 100 requests
   per second against untuned Linux in emulation. Report waiting cost
   alongside throughput and count the operator when it must remain
   connected. The command trial reaches 4,000 lines including its resident
   predecessors. Keep driver policy replaceable and split the next
   experiment at a handoff with a measurable result. The demonstrated
   reasons for retaining the DMA and shutdown checks are the blocked write
   and the need to keep Bluetooth available through recovery.

### Checks and scope

I reviewed the recovery and reporting paths, the experiment records,
the build checks and test cleanup. The hardware conclusions use existing
measurements on one warm boot. No new physical trial, cold boot, model
run or throughput benchmark was part of this review.

- A fresh build from `b55fb41` produced 31 RV64 images with both
  flatteners available. The tracked JSON files under the gate, recipes
  and workloads matched the checkout. All 95 gate boot tests passed
  on QEMU. The Lean model agreed with ten projected recordings and
  left two older recordings undetermined as expected. The handwritten
  corpus had eleven agreements and fourteen expected rejections.
  Trace agreement covers the compared events only.
- The RV64 gate measured 3,387 of 4,000 lines. The largest Stage I x86
  image measured 1,999 of 2,000. These counts exclude the host. The
  [earlier size inventory](bench/results/TRUSTED-BASE.md) is dated.
- The [test cleanup check](README.md#test-coverage) now leaves its
  temporary directory empty. Previously one serial capture and eleven
  inventory transcripts remained, and 14 observer logs were left open.
  The offline suite with the changes in `8fc3376` discovered 2,538
  tests. Of these, 2,238 passed and 300 skipped. It left an isolated `TMPDIR`
  empty and produced no resource warnings. The
  [host reporting tests](tests/test_wifi_board.py) use doubles for
  failed readbacks. The KVM and TCG guests exercised shutdown without
  a radio.

To repeat, use a clean checkout with the [prerequisites](README.md#prerequisites)
and the pinned Lean model built as in the [formal guide](formal/README.md).

```sh
./positron doctor
./positron build
git diff --exit-code -- gate recipes workloads
python3 -m tools.ci_tests tests.test_gate_boot
python3 -m tools.conformance corpus
python3 -m tools.kloc --stage stage2
python3 -m tools.kloc --root gate/x86
python3 -m tools.evidence_index
POSITRON_NO_QEMU=1 python3 -m unittest discover -s tests -t .
for accelerator in kvm tcg; do
  python3 -m bench.wifi_load --command --progress --accel "$accelerator"
done
```

## Earlier implementation review

**16 December 2026 · baseline `e2e675a` · [status after the repair](#status-after-the-repair)**

Two reviews asked complementary questions. Can the operator get control
back? Can the next operator tell what actually happened? **Both answers
can be no.** On the default RV64 layout a workload can disrupt recovery.
Across several controllers, a recorded refusal can hide a partial change
and a recorded success can hide a failure. A more capable worker would
inherit those same blind spots.

The [repair work order](PLAN.md#repair-history) starts with those two problems.
Preserve the working parts, including golden frames exercised on a booted
gate, the narrow register interface, separate client receipts, and the
published negative M4 result. The x86 keyboard experiment established
physical function replacement. Its [screen record](bench/results/X86-LIVE.md#thinkpad-function-replacement)
covers one boot with a human in the loop. Fable also reported that the
headline figures in M2–M5, OPTIMIZE, ROBUSTNESS and LOCAL-AGENT recompute
from the archived data. A reproducible score can still miss the failure
its label suggests it detects.

## Status after the repair

*Added 16 December 2026. The sections below it are the review as written
against `e2e675a` and are kept as the record of what was found.*

Every row was reproduced on the earlier code before it was changed, and
each has a test that fails there. "Open" is what the repair leaves undone.
With every repair merged, `./positron test` ran 2296 tests on QEMU 10.2.1
with 9 skipped and none failing. An earlier run failed one host-time test,
which now runs alone. Timing-sensitive
tests were also seen to fail on a host at load average 19, on the earlier
code as well as this one.

| Finding | State | Evidence | Open |
|---|---|---|---|
| §1 Timer, port and power switch reachable from S/U | Repaired on QEMU | [Gate record](bench/results/GATE-RECOVERY.md); `tests.test_gate_boot.TestGateRecovery` on 1, 2 and 4 harts | The BeagleV-Fire ranges compile and have not run. DMA is still an M6 obligation. A checked cell cannot include the clock. |
| §1 Nested fault changes return privilege | Repaired | same; S and U, valid and faulting reads and writes under load | None known |
| §1 Backstop skips the caller | Repaired | same; a sole running hart stops and the operator reconnects | None known |
| §1 Local activation open to any hart | Repaired: `prepare` names one constructor hart, bound to its memory world and a lifetime | `TestGateTransition`, eight grant cases; [conformance check](formal/README.md) | The capability is still sequential; the grant, not secrecy, is the control. Grant lifetime defaults to 30 s of machine time. |
| §1 Actuator mailbox; 10 MHz assumption | Repaired | `test_local_handoff_may_name_the_hart_that_serves_the_port`; waits use the platform timebase | The 1 MHz profile is compiled, not run |
| §1 Found during the repair: `run` answered `BUSY` for code that had run; `regs` answered before a `run` took effect; an unread port stopped the gate; a stray `BUSY` from the transition lock; no idle hart took the port when its server was given to cargo; the watchdog parked a machine whose operator was talking | Repaired | [Gate record](bench/results/GATE-RECOVERY.md) with before and after counts | Frames abandoned on a stalled port are counted (`portdrops`), not resent. With every hart busy the port is served one receive buffer per heartbeat. The PLIC drain loop is unbounded and no storm was reproduced. |
| §1 Trace agreement with Lean | Built | `python3 -m tools.conformance corpus`; `tests.test_conformance` | A successful local become, a local ack, a rollback and a grant's expiry are inferred, because the gate sends no port event for them. A refused local call is observed from the frozen caller's trap. |
| §2 Mission reconciliation and reconstruction | Repaired | `tests.test_continuity`, `tests.test_history` | Oversight readback is its own variable; a closed history with no obligations is still accepted |
| §2 MindPort partial load | Repaired: answers are refused, partial or unknown, and a retry reconciles from the bytes | `tests.test_mind` | `heal.py` has the same multi-write shape and is unchanged |
| §2 x86 relay loses acknowledgements | Repaired: a queryable receipt per command | `tests.test_x86_relay`, `bench.x86_link` | Receipts are in memory only. Controllers from before this change never confirm, so the relay waits 30 s after Park. |
| §2 Unix controller and provider | Repaired: chosen and delivered replies recorded separately; guest integers range-checked; fork is atomic | `tests.test_unix_world`, `tests.test_durable` | `worlds/unix/bulk.py` still compares guest flags with host constants. Nothing is compared with a real Linux kernel. Power loss during durable creation is untested. |
| §2 Replay and torn transcripts | Repaired: an unrecorded discrete event diverges within a stated window; a torn tail is followed by an explicit gap record | `tests.test_transcript` | `positron replay` has no `--window` option. A recording that stopped watching before its machine trapped now fails strict replay. |
| §2 Debugger scope, failed starts, idle lease | Repaired | `tests.test_machine`, `tests.test_operator_surface` | Tested on a pty and in QEMU, not on a physical serial line |
| §3 Keyboard qualification | Repaired: operation and outcome are decoded; the arithmetic double now fails | `tests.test_x86_writes`, `bench.x86_writes` | Images were not rebuilt locally (no clang); CI builds them |
| §3 Local agent rubric | Repaired: each term is decided from evidence re-read from disk | `tests.test_local_agent` | The published run re-scores as 1 pass, 8 unknown. No real-model run under the new scorer. |
| §3 Interactive verdict | Repaired: interventions and keepalives counted separately; repair needs the fault read back | `tests.test_interactive_world`, `tests.test_mind` | Interrupted loads are covered by test doubles only |
| §3 Owner access and DOS observer | Measured, with `unknown` where no evidence exists | `tests.test_owner_access`; [recording](bench/results/owner-access/measured) | An observer started by the tracker takes its digest from the tracker's own receipt |
| §3 Published results | Indexed: [every report](bench/results/EXPERIMENTS.md#index-of-every-report) has command, raw data, sample and status; [trusted base](bench/results/TRUSTED-BASE.md) separated | `tests.test_evidence_index` | No model identifier exists for the M4 runs. Earlier raw artifacts were rewritten in place and are listed, not restored. |
| §4 CI and the servo failure | Repaired | CI workflow; [servo correction](bench/results/ADAPTIVE-SERVO-v0.md) | The CI log cannot say which of three causes hit the original run. `bench.adaptive_servo`'s live-upgrade stage fails on a loaded host at the baseline too. |
| §5 External worker, two computers, physical RV64, specialization | In progress | [E0 and E1 with a scripted worker](bench/results/OPERATOR-E0-E1.md); [E2 record service in emulation](bench/results/OPERATOR-E2.md) | No model has run. A second supervisor can attach after a kill but nothing starts it. E2's power loss is modelled, not physical. The [two-computer world](bench/results/X86-WORLD.md) is one host standing in for two; native transport and display path remain open. The [matched benchmark](bench/results/SPECIALIZATION-v1.md) measured latency, CPU and size against Linux in emulation only, without a rebuilt kernel, microkernel or unikernel arm; its thresholds are its author's. [E4's first clause](bench/results/OPERATOR-E4-RESIDENT.md) is measured: a resident policy with no authority agrees with the external one. Open from it: the record carries no boot identity, cargo cannot wake cargo except by the tick, and a human's park is indistinguishable from a stop that the supervisor resumes. [E3](bench/results/OPERATOR-E3.md) ran two of three arms and found the supervisor's stale-evidence guard firing on a lost bridge, no decision-maker after an escalation, and machine restart only in the test runner. The board is not attached to this machine. |

## How to read the findings

- **Live** means Fable reported a QEMU reproduction. The two RV64 cases
  still need repository fixtures and independent reruns. No physical
  controller or board was exercised for this review.
- **Probe** means a reviewer reproduced the behavior with an in-memory
  mission, temporary transcript or isolated test double. This identifies
  the failing layer. It does not establish incident frequency on hardware.
- **Source** means the relevant path was inspected. **Reported** means
  the failure still needs a focused check. A **decision** proposes a
  contract or an ownership rule for review.

## 1. Restore operator control

The recoverable constitution requires exclusive control of the timer,
trap vector, port and gate memory. The [Lean model](formal/Positron/Sovereignty.lean)
preserves its modeled reserves and assumes progress and interrupt delivery.
The current Rust implementation violates a premise of that argument.
Successful builds and heartbeat traces cannot establish resource exclusion.

| Priority and evidence | Finding | Required regression or decision |
|---|---|---|
| P0 · Live | The [default PMP layout](gate/src/pmp.rs) protects gate RAM while leaving the timer and operator UART accessible. The one-hart run lost the watchdog. In the four-hart run the workload parked but the port remained unusable. | Reserve both devices across every applicable layout, including restoration after a cell is cleared and after transition rollback. Check effective permissions, resource availability and continued operator control on one and four harts. Include a positive control for ordinary delegated I/O. Keep DMA as a separate M6 obligation. |
| P0 · Live | A fault during a port read inside a [timer trap](gate/src/trap.rs) changed the interrupted hart's return privilege. Three of four busy harts were observed at U instead of S. | Restore the interrupted context from saved state. Compare valid and faulting reads and writes under load. Check privilege, registers, forward progress and the next operator response. |
| P0 · Source | [Backstop parking](gate/src/harts.rs) skips the caller. The watchdog may itself run on a workload hart. | Under genuine silence verify every workload stops within the specified bound, including a sole running hart. Verify the operator can then reconnect. Measure the last workload effect as well as reported state. |
| P0 · Decision | [Local activation](gate/src/transition.rs) checks a sequential ticket and memory ownership. [Entry](gate/src/trap.rs) requires S-mode. Local acknowledgement accepts S/U but also checks the provisional hart, generation, phase and deadline. Unauthorized takeover was reported as a possibility and has not been demonstrated here. | Under the proposed default the operator names the constructor and binds its grant to the current execution context and generation. Keep remote-only preparation available. Test replacement on the same hart, wrong caller, stale grant, expiry, rollback and authorized succession. Verify rescue access after each interruption. |
| P1 · Source | The [polling actuator](gate/src/main.rs) handles run requests but lacks the sysreg service used by parked and trapped harts. [Mailbox deadlines](gate/src/harts.rs) assume 10 MHz while [the board profile](gate/src/platform.rs) specifies 1 MHz. | Exercise cross-hart reads, refusal, cancellation and local transitions with each target role. Derive deadlines from the platform timebase. Compare elapsed time at both clock rates and check for late effects after timeout. |

Use one fixture in [the gate boot suite](tests/test_gate_boot.py) with
every hart busy, plus cases with a polling actuator and parked peers.
Show which hart serviced the request. First reproduce each failure, then
retain the controls and repeat after repair. Bound each test and record the last
observed state on timeout. Count the gate after each patch. The baseline is
3,307 of 4,000 lines, leaving 693.

For model conformance, project recorded prepare, activate, acknowledge,
timeout, rollback and finalize events into the executable Lean transition
model. Compare accepted and refused steps, generation and authority after
each event. Include a deliberately inconsistent trace. Validate register
and device isolation separately on the target. Trace agreement alone
cannot establish the hardware premises.

## 2. Make effects recoverable by a different worker

Record intent, dispatch, observed effect and client outcome separately.
Keep an unresolved operation visible across worker replacement. A new
worker may inspect, continue, compensate or leave the effect in place as
the contract permits. It must know when repeating work could duplicate
an effect. A policy can accept an imperfect result and continue from it.

| Evidence | Failure at the baseline | Acceptance test |
|---|---|---|
| Probe | [Mission reconciliation](harness/contract.py) treated the current revision as newly applied. A failed generation became eligible for a fresh pass on the same interval. | Unchanged readback keeps the failure and interval cursor. A verified new instance may run identical bytes, including a [DOS relaunch](harness/worlds/dos/watch.py). Distinguish instance identity from code hash. |
| Probe | [MindPort](harness/worlds/mind.py) reported a refused load after the first of two writes succeeded. | Interrupt each segment. Preserve known progress and uncertainty, inspect actual bytes and reconcile before retry. Keep pre-dispatch rejection distinct. |
| Probe | The [x86 relay](harness/x86_relay.py) classified an observer exception after a committed command as a client disconnect. Both an update and a final park could lose their acknowledgements silently. | Fail the observer before sending the result. Retain a queryable receipt, surface missing evidence and apply the contract's continuation policy. Include the terminal state and lost network replies. |
| Probe | The [Unix controller](harness/worlds/unix/control.py) recorded `answered` before guest delivery. [Provider](harness/worlds/unix/provider.py) returned `EFAULT` for a bad destination. | Exercise valid and invalid destinations. Preserve the chosen reply and the actual guest result separately. Release the hold exactly once. |
| Probe | [Replay](harness/transcript/replay.py) passed a command-only history with an unexpected discrete trap still queued. A [writer](harness/transcript/writer.py) reopened after a torn tail left an invalid line before new records. | Define a bounded observation window. Check extra events without an expected event and after the final match. Distinguish streams from discrete events. Preserve damaged bytes and explicit gaps across recovery. Test clean reopen separately. |
| Probe | [Mission reconstruction](harness/contract.py) skipped a valid snapshot at the opening event. | Accept a correct first snapshot and reject a changed one. |
| Reported | [Unix provider](harness/worlds/unix/provider.py) may fail outside its errno path on large offsets or leave a partial fork on a full volume. | Test representable limits and allocation failures. Check guest error, process table, resources, file state and continued service. |
| Source and reported | [Machine startup](harness/rig/machine.py) requests a debugger listener without an explicit loopback address. Failed debugger negotiation may leave QEMU alive. [Shell](harness/cli.py) and [MCP](harness/mcp/server.py) can wait on input past the watchdog budget. | Restrict workshop debugging to a local endpoint. Verify listener scope and cleanup after every failed startup stage. Specify whether an idle session holds a lease. Count renewals and test operator loss independently of quiet human input. |

Two temporary transcript checks illustrate the replay gap. Use
`tests.test_transcript.FakeRig` and record a single successful `poke`.
Queue a discrete trap in the test double when replay executes that
command. Strict replay reported a match with one trap left unread.
Separately, append an incomplete JSON object to a valid transcript,
reopen it through `Transcript` and record another command. Validation
and replay rejected the interior damaged line. Keep the original for
diagnosis when starting a new segment.

## 3. Make each claim independently testable

For every scored term, keep a case that passes, a counterexample that
changes the verdict, and a case with missing evidence. Declare the
observation scope and required coverage first. A sampled screen can answer
a sampled question. Continuous claims need evidence covering the interval,
which can include counters or other sufficient summaries.

| Review evidence | What to change |
|---|---|
| Probe · [Keyboard qualification](bench/x86_writes.py) | A double substituted value-preserving arithmetic for fault, spin and park and passed all 13 steps. Decode the displayed operation and outcome alongside session, sequence and value. Test rejection and terminal behavior. Keep disk counters separate. |
| Source · [Local agent](bench/operator/local_agent.py) | The journal reader checks record hashes and sequence. The verdict assigns journal verification a constant success after construction, and a missing file can yield an empty journal. Require explicit evidence for each term, including process replacement and machine continuity. Challenge missing, empty and altered journals. Treat the published 9/9 as a historical runner score. |
| Reported · [Interactive world](bench/results/INTERACTIVE-v0.md) | Count maintenance traffic separately from interventions. Require evidence of the intended fault before awarding repair credit. A healthy run with zero faults answers a different question. |
| Source · [Owner access](harness/worlds/unix/access.py) and [DOS observer](harness/worlds/dos/watch.py) | Owner confirmation asserts preservation flags even though separate receipts check some outcomes. Measure rights and state independently. Compare the intended DOS identity with an observed launch and include a mismatched launch. |
| Reported · [Published results](bench/results/EXPERIMENTS.md) | Label individual healing times and small judgment samples, model and build identity where known, and manually transcribed physical observations. Separate gate size from all trusted host software, firmware and tools needed for each claim. Preserve raw runs by identity, version corrections and link reports to available ledgers. Mark missing records explicitly. |

The experiment index is selective and the machine ledgers in
[`notes/`](notes/README.md) currently cover early milestones through M3.
Inventory reports and their raw inputs, flag missing model versions and
missing ledgers, and link each correction to the affected run. The
[historical exit reports](bench/results/) have been edited in place.
Future measurements should retain their original inputs and revision.

## 4. Establish the test baseline

Fable reported 980 tests with QEMU, five failed subtests and two Linux
baseline errors attributed to missing Clang. The earlier targeted run
passed 46 tests. Neither run establishes a green full suite. The last
three push logs show **two independent CI failures**.

| Push | Observed failure |
|---|---|
| [e2e675a](https://github.com/elazarg/positron/actions/runs/49698791861/job/153090654203) and [8edd11c](https://github.com/elazarg/positron/actions/runs/49695146394/job/153078413612) | Five M0–M4 report subtests compared 974 with 980. Gate and formal jobs passed. |
| [710763f](https://github.com/elazarg/positron/actions/runs/49689705017/job/153059962326) | The live servo test failed the expected breakpoint check. Unit and formal jobs passed. Later successes leave the cause open. |

Keep exit evidence tied to its producing revision. Move live suite counts
to a generated CI summary. Change [report validation](tests/test_reports.py)
to check historical measurements against their artifacts. Reproduce the
servo failure with repeated runs and retain timing and fault records on
failure. Record required tool availability including Clang.

[CI](.github/workflows/ci.yml) runs selected live RV64 paths alongside
host tests and Lean. Add the gate boot suite (77 tests at this revision),
both x86 EFI builds and a TCG smoke run. Fail the job if a mandatory
dependency is missing or a required test is skipped. Keep hardware results separate.

From a configured checkout, use the [build prerequisites](README.md#prerequisites)
and start with these checks. The report test is expected to fail at this baseline.

```sh
./positron kloc --stage stage2
python3 -m unittest tests.test_reports tests.test_continuity tests.test_local_agent
./positron build
python3 -m unittest tests.test_gate_boot tests.test_adaptive_servo
./positron test
(cd formal && lake build)
```

## 5. Decide how far to expand

1. **External operation.** Use [E0–E3](PLAN.md#external-operator-track)
   to compare a scripted worker, a model and healthy controls under the
   same contract. Start with independent client evidence that can disprove
   the worker's success claim. Then interrupt the worker and the relay
   separately. Require the running machine to survive both, sequence
   asynchronous input and report gaps. Measure latency, lost or repeated
   inputs and unnecessary interventions. Zero interventions can succeed.
2. **Two computers.** First demonstrate keyboard input, external simulation
   and local display in a hosted VM. Replace the simulator mid-session
   while keeping the same visible world. Test disconnect and recovery
   against an explicit offline policy. The [current relay](harness/x86_relay.py)
   owns QEMU and rejects unpredicted changes. A native transport and
   general display path remain separate x86 work. E4 moves the worker
   inside after the external reference is measurable.
3. **Physical RV64.** When hardware is available, capture a cold
   [BeagleV-Fire hello](gate/targets/beaglev-fire.md#boot-media-and-cold-boot).
   Then qualify reserve protection, monitor dependencies, DMA confinement
   and exclusive handoff. A hello alone leaves M6 open.
4. **Specialization.** [M2](bench/results/M2-exit.md) measured POSITRON
   relative to Linux at 1.128× p50 latency, 0.608× p99 and 1.269× CPU
   per request. It passed a 2× latency threshold. [Criterion 3](DESIGN.md#13-falsification-criteria)
   remains open. Predeclare overhead and simplicity metrics, compare
   repeated matched trials against a tuned fixed implementation and
   publish spread and full dependencies. Use the same execution mode
   on both sides. Check RV64 and machine-mode support before proposing
   KVM. Retain matched emulation or matched physical runs where needed.

## Workshop and CI repair

The workshop owns the QEMU child during startup. The debugger argument
selects IPv4 loopback, which still requires a trusted local host. Every
exception from spawn or handshake passes through teardown before retry
or propagation. This includes cancellation before context entry succeeds.
The teardown closes both clients, attempts termination and escalates to
kill on timeout. Cleanup assumes the OS accepts those operations. The
test doubles in `tests.test_machine` force negotiation failure and
interruption and check the address, process wait, socket and log closure.

The [earlier job](https://github.com/elazarg/positron/actions/runs/49675311703/job/153010013234)
reported 974 tests with 214 skipped. Report tests compare each historical
quotation with that archived summary. They cannot attest the original CI
service. The host job prints its own totals, and mandatory RV64 runs
reject empty suites, failures, errors and skips. A green host job alone
says nothing about boot coverage. The separate EFI job builds both
variants and checks the self-test under TCG.

Repeat with `python3 -m unittest tests.test_machine tests.test_reports`
and `python3 -m tools.ci_tests tests.test_gate_boot tests.test_adaptive_servo`
after building. The servo failure was later reproduced by confining the
run to two busy CPUs. Three causes were found and fixed; see the
[status table](#status-after-the-repair).
