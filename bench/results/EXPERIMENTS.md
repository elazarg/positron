# Changing a machine during service

A client sees a service. An operator can change which code, processor or
memory supplies it. The useful question for each change is **which observation
would reveal a broken promise?** These experiments exercise separate parts of
that question on RISC-V and x86-64 machines in QEMU.

The [combined implementation review](../../REVIEW.md) describes open
recovery defects and limits on the evidence behind individual scores.

## Choose a demonstration

Start `./positron dashboard --open` from the project root to inspect archived
runs. For a fresh machine, follow the [build instructions](../../README.md#running)
and use the commands below. Choose unused work directories. The terminal
and server can run in separate processes.

| Question | Command after building | Evidence and limit |
|---|---|---|
| Can the x86-64 gate recover from a user fault and a spinning program? | [Build the EFI probe](../../gate/x86/README.md) and run `./positron bench x86-boot` | [Cold USB boots](X86-BOOT.md) with two accelerators. The [first physical operator run](X86-LINK.md#thinkpad-usb-run) passed. |
| Can a second computer install and correct an x86 function after boot? | [Start the paired operator](../../gate/x86/OPERATOR.md#windows-companion) and try Load and Run | [Live correction](X86-LIVE.md) over the hosted relay. [Physical replacement](X86-LIVE.md#thinkpad-function-replacement) used screen photos and local keyboard entry. |
| Which observations does the owner require? | `./positron bench oversight` | [Three policies](CONTINUITY.md) cover worker loss, selective evidence and a case requiring no intervention. |
| Could a candidate fail during play? | `./positron bench rehearse` | [Play ahead](CONTINUITY.md#playing-ahead) checks a chosen path on separate PCs. |
| How much does a successful run establish? | `python3 -m bench.robustness` | The [robustness review](ROBUSTNESS.md) combines live measurements with isolated operator and replay probes. This command runs only the probes. |
| Can the service generate its own implementation? | `./positron bench synthesize --compare` | [Synthesis](SYNTHESIS.md) tests a bounded native compiler, two locations for the same decision, placement and the limits of portability. |
| Can the operator tune a service while its traffic changes? | `./positron bench optimize --live` | [Live optimization](OPTIMIZE.md) checks all returned sectors and classifications on one connection. The first implementation uses two bounded strategy families. |
| Can another job use the same memory while the original stream stays correct? | `./positron bench exchange --live --tangled` | [Exchange](EXCHANGE-v0.md) checks each output word and attempts a store after revocation. It assumes a particular frame interface and cooperating endpoints. |
| Can an external PC keep its disk through a game import and reboot? | `./positron world dos` | The [MS-DOS check](DOS-v0.md) records drive grants, a saved score and a program imported through a second terminal. DOSBox-X provides PC hardware. |
| Can an ordinary shell keep using an open file through a provider change? | `./positron world unix --evolve --workdir run/lab` | [Unix evolution](UNIX-EVOLUTION-v0.md) measures held calls, native handlers, recovery and descriptor continuity. The host provides dispatch and session state. |
| Can an operator infer a missing feature from an undisclosed task? | `./positron world unix --policy optimistic --workdir run/blind` | The [blind trial](OPTIMISTIC-v0.md) exposed useful additions, incompatible code and visible delays. Arrange a [live operator](../../worlds/unix/OPTIMISTIC.md) before starting. |
| Can a late command be withheld while later ticks continue? | `./positron bench control-loop --workdir run/clock` | The [RTC runs](CONTROL-v0.md) compare three 64-release windows with guest journal entries. Timing depends on the host. |
| Can a failed successor leave the commit sequence intact? | `./positron bench control-handoff --workdir run/handoff` | The [handoff verdict](control-handoff-v0/verdict.json) records 36 commits across rollback and replacement, with gaps while interrupts were quiesced. |
| Can a guest learn, lose control and qualify again? | `./positron bench adaptive-servo --workdir run/servo-trials` | The [servo report](ADAPTIVE-SERVO-v0.md) pairs adaptive and fixed runs. One guest-local recovery handles a known breakpoint. The plant is simulated. |
| Can two nodes transfer authority when the release frame is lost? | `./positron bench federate --workdir run/nodes` | The [two-node run](CONTROL-v0.md#two-node-transfer) checks sequencing and duplicate rejection. It assumes a trusted link and both machines stay alive. |

**Who is acting?** The Exchange console waits for a person or a second
process. Its `auto` command runs local code. The [Exchange guide](../../workloads/exchange/README.md)
also describes batch execution and reusing prior solutions. The [Unix worker](../operator/README.md#live-unix-worker)
can accept local decisions or explicitly invoke a model. The model adapter
has been exercised offline. Launching the dashboard starts no inference.

## Inspect the evidence

In **Sessions** search for the recording path in the table. Use the slider
or the trace to move to a record. The [dashboard guide](../../harness/dashboard/README.md)
explains live controls, snapshots, missing readings and exported traces.

| Recording under `bench/results/` | Records | What to compare |
|---|---|---|
| `exchange-v0/adapt` | 76, 166–173, 314 | A candidate runs against separate input. Hart 2 loses its shared grant, the test store faults, and the two workers start their new jobs. The later counter read shows 106,569 verified frames. |
| `exchange-v0/controls/exclusive` | 25 | This time the producer attempts the stale store. Compare the owner and fault address with the replacement trial. |
| `m2-exit/positron` | 61, 89–92 | Match PLIC 8's target to the network driver's entry in the inventory. The guest also probed empty slots on the bus. |
| `adaptive-servo-v0/live-upgrade` | 114 | The operator records an installed controller's entry and digest. Use the [guest samples](adaptive-servo-v0/live-upgrade/samples.json) to see which proposals earned authority. |
| `federate-v0/source` and `federate-v0/destination` | Source 165 and 184, destination 142 | Match the dropped frame, retry and receipt by SHA-256. The receiver references the sender's record number. The two clocks have no shared sequence. |

Port records, guest measurements and client observations answer different
questions. A controller can report success before any client has observed it.
In the Unix trial, for instance, the supervisor met all nine hold deadlines
and a person still waited over ten seconds twice.

## Recheck a result

The 24 recordings added across Exchange, control, adaptive servo and
federation contain 3,064 port records. Each `transcript.jsonl` belongs with
its `transcript.jsonl.blobs/` directory. These checks work without booting a
guest or calling an external model.

```sh
./positron replay bench/results/exchange-v0/adapt/machine/transcript.jsonl --rig none
POSITRON_NO_QEMU=1 python3 -m unittest tests.test_exchange tests.test_control_loop \
  tests.test_adaptive_servo tests.test_dashboard
```

The first command checks record structure, sequence order and payload hashes.
The tests also reconstruct final frames, examine the journals and validate
recorded samples. Browser playback reconstructs past observations. To
exercise the current binaries, build them and run `./positron test` with QEMU
available. The [Lean models](../../formal/README.md) have a separate check,
`(cd formal && lake build)`.

### Local verification on 2026-12-15

The full suite passed all 813 tests with Python 3.14.4, QEMU 10.2.1 and
rustc 1.97.1. Lean 4.32.2 built the mechanism models. The gate occupied
3,307 of the 4,000 lines allowed by the Stage II budget. Rebuilding from a
clean copy reproduced the tracked manifests for both QEMU and BeagleV-Fire,
including the 33,112-byte unsigned HSS payload. No physical board was used.

Chrome checks covered replay and fault links, the network interrupt path,
live demo startup and shutdown, an operator message sent from a second
terminal, process observations during a BusyBox session, and rewind across
two published controller snapshots. The page fit viewports from 320 to
1,366 pixels wide. These interaction checks used the local server and
required no inference service.

## What is still open

The [external oversight experiment](../operator/OVERSIGHT.md) asks whether
a replaceable decision worker can recognize when its own diagnostics hurt
a service, correct the problem and verify the client outcome. That requires a
separate witness. The [plan](../../PLAN.md#external-operator-track)
keeps those checks in place as execution moves onto the supervised machine.
Physical boot and device confinement have their own
[board acceptance procedure](../../gate/targets/beaglev-fire.md).
