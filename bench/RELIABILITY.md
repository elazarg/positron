# What the operator can verify

20 December 2026. This guide covers the repairs since `de1bd9c`.
The running examples use host processes, disposable folders and QEMU.
No step here needs a USB installation, a physical radio, an internal
drive or an online model.

**Start with one missing reply.** A caller asks the radio driver for a
report. The link drops. The dashboard resumes. The receiver returns the
original reply when the caller retries. Three questions now have
different answers.

| Question | Evidence | Result in the [guest experiment](results/GANGLION.md#when-the-reply-outlives-the-driver) |
|---|---|---|
| Did the earlier request receive an answer? | Matching receipt, ordered response and one sequence advance | Yes in all 16 interrupted cases |
| Is the driver still there? | A separate resident program record with the current sequence | No in all 16 cases |
| Is a physical transfer finished? | Device and remapper observations | Unknown. These guests have no radio. |

The same distinction matters for a pending copy, a replacement worker
and a change to the gate. Retain the evidence for an earlier operation.
Check what is present now before choosing the next action.

## Recovery in the machine

| Area | What changed | Evidence and boundary |
|---|---|---|
| RV64 handoff | Parking restores the per-hart stack top. Rollback restores supervisor registers. A failed PMP restoration leaves the affected hart unavailable. | [Linked stack budgets](results/GATE-STACK.md) on both release images and a busy four-hart rollback in QEMU. The estimate assumes the pinned compiler and one nested fixup. A physical PMP failure remains untested. |
| RAM and devices | Both activation paths check live ownership. Code and shared memory must be in the platform RAM window. Device access stays withheld until the successor acknowledges. | [Transition contract](../gate/README.md#recheck-the-transition-boundary) and [platform assumptions](../gate/PLATFORM.md). Shared RAM survives rollback. The operator still accounts for parked users, aliases and device transfers. |
| Interrupts and time | The gate reserves interrupt controller configuration, limits claims per turn, orders hart transitions and tracks silence monotonically. | [Platform limits](../gate/PLATFORM.md) include working timers and returning device accesses. Continuous level-triggered reassertion on silicon is open. |
| Formal comparison | The projector distinguishes assumptions, computations and gate reports. A later phase or authority reading can contradict a proposed rollback. The live checks compare wire values, refusal details and actual handoffs. | [What is observed](../formal/README.md#observed-and-inferred) and [proof scope](../formal/README.md). Proofs have explicit validation and interrupt-delivery premises. The gate reports its own state. |
| x86 faults and input | The operator image reports two bounded user execution errors and keeps the previous value. Input tests cover short mouse reports and keyboard results in the emulators. | [User execution errors](../gate/x86/OPERATOR.md#user-execution-errors) and [keyboard qualification](results/X86-LINK.md#keyboard-qualification). Supervisor failures, invalid exception frames and catastrophic hardware faults can still halt the machine. |
| Removable boot | The host checks slot selection, reads files back directly where supported, and tests an unconfirmed trial through a restart. | [Halted trial](results/BOOT-CYCLE.md#a-trial-that-cannot-confirm-itself) on disposable images. Physical power interruption and storage durability remain separate tests. |

## Continuity in the operator

* **Workspace.** An unavailable revision remains pending. The editor
  schedules another check after an interrupted attempt and keeps later
  edits separate. In [20 folder trials](results/WORKSPACE.md#whose-copy-did-i-see)
  two operations remained unresolved. Even matching bytes could leave
  the author unknown. Local recovery is opt-in on a selected store.
  The conversation stays in memory.
* **Host services.** The Unix provider checks the working directory
  before replacing an image and uses guest flag definitions. The terminal
  filters output and restores state on exit. The [media contract](../protocols/media.md)
  matches the sink. Image checks cover build sidecars and overlapping
  co-resident load plans. Constructor outcomes and RTC sample bounds
  have separate checks.
* **Operation history.** The ledger retains revised obligations. Partial
  writes preserve their acknowledged prefix. [Repair tests](../tests/test_heal.py)
  reconcile interrupted work with live bytes and the frozen context.
  Unknown outcomes stay distinct from refusals. Both replay entry points
  report gaps and accept a window. A synced terminal digest detects lost
  complete lines when the seal is available. Losing the seal itself
  leaves a limit on what replay can establish.
* **Operator tools.** A late debugger reply cannot satisfy the next
  command. Unavailable registers remain unavailable. The serial reader
  can recover a later complete frame inside the command deadline.
  Startup failures release owned processes and files. Tests cover
  malformed requests, relay reconnects, bounded adviser reads, deep
  device trees and interrupted terminal sessions.
* **Idle time.** Draining a QEMU serial connection kept the trap stream
  readable in a [paired test](results/IDLE-TRAPS.md). The
  [two-node runner](results/CONTROL-v0.md#keeping-both-gates-attended)
  renews each ready endpoint while the other occupies the foreground.
  A busy local acknowledgement can still fail a transfer. The mailbox
  deadline and the gate's loss-of-contact behavior remain unchanged.
* **x86 records.** Relay journals isolate torn tails. [Wi-Fi job
  receipts](WIFI.md#recovering-observations-from-an-interrupted-job)
  separate attempts, observed progress and cleanup. The dashboard tracks
  activity counters independently of the selected view. [Sequenced
  reports](results/X86-BLE.md#sequenced-touch-reports) are a guest result.
  Earlier physical builds keep their old protocol.

## What can be rescored

The scorer verifies the last covered boot and client observations.
A worker's own statement cannot supply the new input it claims the
client applied. A replacement supervisor keeps probation and exclusions.
Worker journals have one writer and bounded shutdown. New runs keep
private decision metadata apart from shareable observations.

* [E0 and E1](results/OPERATOR-E0-E1.md) check heartbeat coverage
  through the end of a run. In an ordinary shutdown the runner closes
  the rig before recording the final transcript length. A slow stop
  previously put the closing note outside the 0.5 s tolerance. Run
  `python3 -m unittest tests.test_operator_e0.ClosingTests tests.test_interactive_world.ShutdownTests`
  to exercise a simulated 700 ms delay and interrupted cleanup.
  The live E0 tests compare the count with the complete transcript.
  In a handover test the sampler stopped 1.38 ms before the final
  window ended. The [echo client](operator/e0_client.py) now waits for
  that boundary even when the last reply is fast. Run
  `python3 -m unittest tests.test_operator_e0.ClientScheduleTests`
  for a fast reply and a reply that arrives after a timeout. After
  `./positron build`, run `python3 -m unittest tests.test_operator_e0.LiveTests`
  to check client and sampler coverage in QEMU. The gap between
  supervisors still fails the monitoring requirement.
  [E2](results/OPERATOR-E2.md) checks the boot timeline against the
  client's record. A truncated positive prefix cannot settle the remaining work.
* [E3](results/OPERATOR-E3.md#what-can-be-recomputed) retains the
  original scores. Thirty of 88 trials have all supervised port
  observations. Fourteen have derived history only for the port.
  Forty-four also lack client and sampler logs. Missing observations
  remain unknown. The live test requires durable records, closed
  decisions and a verdict consistent with the first full verification
  window after a kept repair. A measured deadline miss still fails
  the benchmark even when the test correctly detects it. The
  [supervisor](operator/README.md) records an unknown prediction on
  an early rollback. The live test checks the guard, restore readback
  and timing before accepting that outcome. On failure it prints the
  decision timeline without client data.
* M3, M4 and M5 now distinguish unobserved human involvement,
  measured installed components, actual publication and rollback
  timing. A free-text substring cannot grant permission to wait.
  [Specialization S2](specialization/PREDECLARATION.md#evidence-note-20-december-2026)
  used address deduplication under an amendment made before scoring.
  New runs retain translation logs for recounting. The older logs
  cannot be reconstructed from their totals.
* The [recording history](results/EXPERIMENTS.md#raw-artifacts-rewritten-after-publication)
  lists 24 raw paths changed after the preservation rule. The current
  check compares new commits with their base. It cannot recover
  observations that were never saved. Keep each new run in a fresh
  directory.

## Recheck

Run from the repository root. These checks read recordings and test
local code. The [Wi-Fi report experiment](operator/BODY.md#which-program-answered)
has a separate command for fresh guest boots.

```sh
python3 -m bench.operator.report_owner --replay
python3 -m bench.operator.visual_cue --replay bench/results/ganglion/visual-cue-v1/guests.json.xz
python3 -m bench.wifi_handbook --staged
python3 -m tools.evidence_index --check-immutable de1bd9c
python3 -m unittest tests.test_gate_stack tests.test_copy_handoff tests.test_visual_cue \
  tests.test_report_age tests.test_report_owner tests.test_touch_reports \
  tests.test_operator_e3.RecoveryChecks tests.test_operator_e3.PublishedRun
```

## Before the emulator tests

The [first CI job](../.github/workflows/ci.yml) checks both guide archives,
the raw recording history, gate sizes and ten portable and study budgets.
Run the following on a full checkout. The EFI builds use Clang 21 and
LLD 21 in CI. They require no emulator, paired files or signing key.

```sh
python3 -m bench.wifi_handbook --staged
python3 -m tools.evidence_index --check-immutable 10fd0498
python3 -m tools.kloc --stage stage2
python3 -m tools.kloc --root gate/x86
python3 -m tools.ci_images --studies
```

The [builders](../tools/ci_images.py) compile the portable kit, a
development entry with an empty dashboard pin, Input Lab under both
wrappers, and the copy editor and its transport. They also compare
the embedded Input Lab manifests. Substituting the `bench/input_lab`
directory from `c7a7c290` into a disposable copy reproduced the
[oversized workspace](results/INPUT-LAB.md#the-panel-renders-the-trace).
The repaired workspace used 1,939 of 2,000 lines. This check says
nothing about input delivery or a successful transfer.

The [concurrency group](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)
is specific to the workflow, event and Git ref. A new push cancels
superseded work on the branch. A pull request keeps its own run.
Every replacement checks raw history back to the immutability rule,
including edits later undone. Only a completed run supplies a verdict
for that commit. The summary names failing tests alongside recorded
timing verdicts. No live test is retried by this workflow.

## Full run

For the full run follow the [build instructions](../README.md#running)
and the [CI workflow](../.github/workflows/ci.yml). It builds the
pinned Lean model, RV64 workloads, board payload and four EFI variants.
The host, live emulator and isolated timing suites run separately.
Use `python3 -m tools.conformance corpus` for the formal recordings.
Read the actual skips in the test summary. Linux cannot exercise the
Windows rename test. CI also allows the stager test that needs the
original locally built, signed dual-laptop EFI. It checks the catalog
and builds disposable images without the owner's signing key.
