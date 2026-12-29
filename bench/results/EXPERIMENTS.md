# Changing a machine during service

A client sees a service. An operator can change which code, processor or
memory supplies it. The useful question for each change is **which observation
would reveal a broken promise?** These experiments exercise separate parts of
that question on RISC-V and x86-64 machines in QEMU.

The [recovery guide](../RELIABILITY.md) describes repairs and the
remaining limits on the evidence behind individual scores.

The tables in the next three sections are a guided selection. The
[index of every report](#index-of-every-report) lists the other documents
in this directory with the command, raw data, sample size and status of each.
[What the gate's size does and does not cover](TRUSTED-BASE.md) separates
the gate from the host software each claim depends on.

## Choose a demonstration

Start `./positron dashboard --open` from the project root to inspect archived
runs. For a fresh machine, follow the [build instructions](../../README.md#running)
and use the commands below. Choose unused work directories. The terminal
and server can run in separate processes.

| Question | Command after building | Evidence and limit |
|---|---|---|
| Can the x86-64 gate recover from a user fault and a spinning program? | [Build the EFI probe](../../gate/x86/README.md) and run `./positron bench x86-boot` | [Cold USB boots](X86-BOOT.md) with two accelerators. The [first physical operator run](X86-LINK.md#thinkpad-usb-run) is one session transcribed by hand from screen photos that are not archived, with no hash of the binary that ran. |
| Can a second computer install and correct an x86 function after boot? | [Start the paired operator](../../gate/x86/OPERATOR.md#windows-companion) and try Load and Run | [Live correction](X86-LIVE.md) over the hosted relay. [Physical replacement](X86-LIVE.md#thinkpad-function-replacement) used screen photos and local keyboard entry. |
| Which observations does the owner require? | `./positron bench oversight` | [Three policies](CONTINUITY.md) cover worker loss, selective evidence and a case requiring no intervention. |
| Could a candidate fail during play? | `./positron bench rehearse` | [Play ahead](CONTINUITY.md#playing-ahead) checks a chosen path on separate PCs. |
| How much does a successful run establish? | `python3 -m bench.robustness` | The [robustness review](ROBUSTNESS.md) combines live measurements with isolated operator and replay probes. This command runs only the probes. |
| Can a machine try an interrupt handler before using it? | `./positron bench reflex-lab --profile drift --trace` | A [resident firmware model](REFLEX-LAB.md) revised a timer. A separate trial [recovered a pending read](REFLEX-LAB.md#keeping-a-late-report-pending). |
| Does a driver need to identify its controller? | `./positron bench reflex-lab --discover --pair --trace` | [Changing a deadline](CONTROLLER-DISCOVERY.md) changed the questions. A controller that went quiet after a read escaped every calibration probe. |
| Can a driver learn that a read hides the next report? | `./positron bench reflex-lab --effects --pair --trace` | [Acting before the next observation](READ-EFFECTS.md) distinguished two slots. Both still had sixteen possible explanations. |
| Can the resident disprove its own driver before installing it? | `./positron bench reflex-lab --memory --pair --trace` | [Changing an earlier read](CONTROLLER-MEMORY.md) exposed a missed arrival. A device with a longer memory passed all probes. |
| Can the editor keep working if the machine checking its copy disappears? | `./positron bench readback /tmp/new-trial --revision-only` | [A replacement guest](READBACK.md#when-the-reader-disappears) checked the original revision on a fresh read while the newer draft stayed open. |
| How far can a confirmed write continue after a radio outage? | `./positron bench keep-radio /tmp/new-radio-trial` | [A simulated USB radio](KEEP-RADIO.md) let the editor resume between pages and recover a lost page when the same service ruled out a write. A refused disconnect left editing live. |
| Can a worker know the next step while the result is unknown? | `python3 -m bench.control_language.scope` | [The hosted copy](CONTROL-LANGUAGE.md) required different distinctions to propose a step and to explain its outcome. |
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

## Index of every report

Every other Markdown file in this directory has one row. `python3 tools/evidence_index.py`
fails if a report has no row, if a row links raw data that does not exist,
or if a run directory is referenced by no report. The check covers names
and links. It does not judge whether a status is deserved.

A status says what kind of evidence stands behind the report. It is not a
grade. A row can carry several.

| Status | Meaning |
|---|---|
| `measured-in-emulation` | Recorded by the harness from QEMU or another emulator. No physical computer ran the code. |
| `physical` | Includes an observation of a physical computer. |
| `single-run` | One run per condition. There is no repeat and no spread. |
| `small-sample` | Repeated, but with too few samples for the statistic quoted: three trials per arm, or a p99 from 30 samples. |
| `manual-observation` | A person or assistant read a screen or terminal. The observation was not machine-recorded. |
| `scripted-controller` | The operator's decisions came from host code written together with the scenario. |
| `model-in-loop` | A language model made at least one decision. The row says whether its identity was recorded. |
| `self-authored-rubric` | The tasks and the scoring were written by the system's author. |
| `dirty-tree` | The report says the run used uncommitted changes. The commit it names is a base, and the code is identified by the publishing commit. |
| `verdict-only` | A summary is archived without the transcript behind it. The run cannot be replayed. |
| `test-only` | The evidence is a test that passes. No run is archived. |
| `no-raw-data` | Nothing but the report is archived. |
| `rewritten` | A raw artifact was overwritten after publication. See [the list below](#raw-artifacts-rewritten-after-publication). |
| `superseded` | A later report replaces this one. |
| `reference` | An explanatory document. It reports no measurement of its own. |

Every transcript's session header names the commit that was checked out. It
has no field for uncommitted changes. In all 32 run directories that record
a commit (120 transcripts), the named commit is the parent of the commit
that published the run, which is what a run made just before committing its
own code looks like. Only [INTERACTIVE-v0](INTERACTIVE-v0.md) and [LOCAL-AGENT-v0](LOCAL-AGENT-v0.md)
state a clean tree. For the rest, treat the publishing commit as the best
available identity of the code.

Run `python3 -m unittest tests.test_reports tests.test_evidence_index`
from the checkout to check these tables. The M0 and M1 inventory checks
derive the measured names again from both transcripts and require the
quoted rows, including M0's opening summary. Replay counts and named
regions also have to be present. These are consistency checks against
the available recordings, including the historical edits below.

Rebuilding pinned guest inputs and the historical guides needs full
Git history. On a shallow checkout only the checks that need a missing
commit skip. Their messages identify the commit and the command
`git fetch --unshallow`. A missing pin in a full checkout is an error.

Commands assume a built checkout (`./positron build`) and an unused work
directory. Where a row gives `--ledger`, the path is deliberately outside
`notes/` so a repeat does not overwrite a published ledger. Commands marked
*derived* are not documented elsewhere. They were worked out from the
script's arguments on 2026-12-16 and checked only as far as `--help`.

### Milestone reports

| Report | Claim | Reproduce | Raw data | Sample | Status |
|---|---|---|---|---|---|
| [M0 exit](M0-exit.md) | An operator loads and runs `hello` through debugger verbs with no machine-side code, and the transcript replays to the same UART output. The judgment benchmark shows no task where a model beat a script. | `./positron demo m0` and `./positron bench judgment --all` | [`m0-exit/`](m0-exit/), [host suite totals](suite-765301f.json) | 1 demo run: 21 records, 14 commands replayed | `measured-in-emulation`, `single-run`, `self-authored-rubric`, `rewritten` |
| [M1 exit](M1-exit.md) | The gate boots `hello`, an echo reflex runs with no gate involvement per interrupt, and a hostile reflex is recovered without resetting QEMU. | `./positron demo m1` and `python3 -m unittest tests.test_gate_boot` | [`m1-exit/`](m1-exit/) | 1 demo run: 26 commands replayed, 4 observation mismatches tolerated by a non-strict replay | `measured-in-emulation`, `single-run`, `rewritten` |
| [M2 HTTP checkpoint](M2-http.md) | An S-mode HTTP workload answers through a separate virtio-net owner with no gate call on the packet path. | `python3 -m unittest -v tests.test_http` | none | Live tests only | `measured-in-emulation`, `test-only`, `superseded` |
| [M2 service checkpoint](M2-service.md) | One machine built through the gate returns one exact HTTP response with zero operator commands, and four network commits reconcile with the ledger. | `python3 -m bench.m2_service --workdir run/m2-service --ledger run/m2-service/ledger.json` (*derived*) | [`m2-service/`](m2-service/) | 1 run, 1 request. Separate paired lease trial at 100 Hz with `python3 -m bench.m2_lease`. | `measured-in-emulation`, `single-run`, `superseded` |
| [M2 shell checkpoint](M2-shell.md) | A native S-mode shell answers several commands on one TCP connection. | `python3 -m unittest -v tests.test_shell` | none | Live tests only | `measured-in-emulation`, `test-only` |
| [M2 exit](M2-exit.md) | HTTP latency is within 2× of a minimal Linux guest on the same emulated machine, with zero model tokens. Ratios: p50 1.128×, p99 0.608×, CPU 1.269×. | `python3 bench/linux/build.py`, then `python3 -m bench.m2_compare --workdir run/m2-exit --ledger run/m2-exit/ledger.json` (*derived*) | [`m2-exit/`](m2-exit/) | 1 run per guest, 200 requests after 20 warm-ups | `measured-in-emulation`, `single-run`, `rewritten` |
| [Specialization benchmark v1](SPECIALIZATION-v1.md) | Falsification criterion 3 scored under a predeclared rule against untuned and tuned Linux: undetermined on overhead (latency better, idle CPU 12.8× worse) and on simplicity (machine bytes 0.002×, with host construction 0.70×). | `python3 -m bench.specialization.run scored --out run/specialization-v1`, then `simplicity` and `score` with the same `--out` | [specialization-v1](specialization-v1/) | 30 complete blocks of 3 arms; 193 boots, 96 invalid and published, 10 of them excluded by a recorded deviation | `measured-in-emulation` |
| [M3 progress](M3-progress.md) | One checksum job runs inside a 64 KiB PMP cell and returns the host-computed digest. | `python3 -m bench.m3_checksum --workdir run/m3-checksum --ledger run/m3-checksum/ledger.json` (*derived*) | [`m3-checksum/`](m3-checksum/) | 1 run | `measured-in-emulation`, `single-run`, `superseded` |
| [M3 exit](M3-exit.md) | Three workloads and a NIC owner occupy four harts, one inside a PMP cell. An injected corruption of NIC code is repaired with no person acting, 25.040 ms from trap to exact response. | `python3 -m bench.m3_society --workdir run/m3-society --ledger run/m3-society/ledger.json` (*derived*) | [`m3-society/`](m3-society/) | 1 run, 1 injected fault, 1 recovery time | `measured-in-emulation`, `single-run`, `scripted-controller` |
| [M4 progress](M4-progress.md) | First numeric workload-shift comparison: adaptive arms score 10/10, static arms 9/10. | Same as the first M4 exit command | [`m4-shift-v1/`](m4-shift-v1/) | 5 arms × 3 machines, 3 model calls | `measured-in-emulation`, `small-sample`, `model-in-loop`, `self-authored-rubric`, `superseded` |
| [M4 exit](M4-exit.md) | Adaptation beats static policy on two task families, and a live model ties a deterministic planner at far higher latency and cost. | `python3 -m bench.m4_compare --workdir run/m4-shift --trials 3 --arm static --arm keyword --arm planner0 --arm hand --arm mind --mind-command CMD` and `python3 -m bench.m4_diagnosis_compare --workdir run/m4-diagnosis --trials 3 --arm static --arm adjacent --arm planner0 --arm hand --arm mind --mind-command CMD` (*derived*; the `CMD` used was not recorded) | [`m4-shift-v1/`](m4-shift-v1/) [`m4-diagnosis-v1/`](m4-diagnosis-v1/) | n = 3 machines per arm (shift) and per arm per scenario (diagnosis); 9 model calls; no model identifier or version in the data | `measured-in-emulation`, `small-sample`, `model-in-loop`, `self-authored-rubric` |
| [M5 transition timing](M5-transition.md) | 30 handoffs and 100 forced rollbacks complete, each below one watchdog period. | `./positron bench transition --workdir run/transition` | [`m5-transition/`](m5-transition/) | 1 machine; 30 handoffs, so the p99 is the maximum; 100 rollbacks; RAM-only 64 KiB probe | `measured-in-emulation`, `single-run`, `small-sample`, `rewritten` |
| [M5 progress](M5-progress.md) | A virtio-net owner crosses a fenced local `become`, and the successor continues the same Ethernet streams. | `python3 -m unittest -v tests.test_net_become` | none | Live tests; the report states five consecutive passes | `measured-in-emulation`, `test-only` |
| [M6 progress](M6-progress.md) | Pre-hardware work for BeagleV-Fire: a target profile, a boot payload and read-only preflight instruments. The report claims no physical result. | `python3 -m unittest tests.test_beaglev_image tests.test_m6_preflight tests.test_m6_iopmp_roundtrip tests.test_polarfire_mpu tests.test_serial` | none | Synthetic tests; no board | `test-only` |

### Experiment reports

| Report | Claim | Reproduce | Raw data | Sample | Status |
|---|---|---|---|---|---|
| [Resident reflex lab](REFLEX-LAB.md) | An RV64 workload learned a timing model and repaired generated code. Two late changes escaped review. A second table recovered one pending read. | [Run and compare](../../workloads/reflex-lab/README.md#repeat-the-measurements) | [reflex-lab/](reflex-lab/) | 11 scenarios, 15 proposals at fixed calibration, ten interrupted streams and 144 table edits at five wake times. Host sweep over 42,008 schedules and seven timed passes after warmup | `measured-in-emulation`, `small-sample`, `self-authored-rubric`, `dirty-tree`, `verdict-only` |
| [Controller discovery](CONTROLLER-DISCOVERY.md) | An RV64 resident chose working service rules without identifying the controller. The task planner lost four packets on a device outside its family. | [Recheck decisions or repeat the run](CONTROLLER-DISCOVERY.md#how-to-reproduce-it) | [reflex-lab/discover-cff16fec/](reflex-lab/discover-cff16fec/) | Two boots, each with 64 controllers and two extra devices, two deadlines and two strategies. 264 continuous streams and 135,168 short host replays per boot | `measured-in-emulation`, `small-sample`, `self-authored-rubric`, `verdict-only` |
| [Effects of a read](READ-EFFECTS.md) | The resident predicted when a read would silence a notification. A six-bit generator preserved every winning handler with at most 48 candidates. | [Original](READ-EFFECTS.md#how-to-reproduce-it) and [smaller search](READ-EFFECTS.md#fewer-candidate-handlers) | [First search](reflex-lab/effects-9432cafd/) and [comparison](reflex-lab/effects-5145e15b/) | Two original boots and one full replay, with 1,040 continuous streams and 532,480 short host replays each. All 8,748 task and belief combinations and six paired startup measurements | `measured-in-emulation`, `small-sample`, `self-authored-rubric`, `verdict-only` |
| [Controller memory](CONTROLLER-MEMORY.md) | An RV64 resident found counterexamples to 504 of 512 proposed handlers and checked its revisions with unchanged handler state. | [Replay or repeat](CONTROLLER-MEMORY.md#how-to-reproduce-it) | [reflex-lab/memory-03716ae3/](reflex-lab/memory-03716ae3/) | Two boots, each with 512 arrival maps and one extra device at two settings. 1,026 continuous trials and 525,312 short replays of measured handlers per boot. Host search over all 262,144 pairs of arrival and quiet maps | `measured-in-emulation`, `small-sample`, `self-authored-rubric`, `verdict-only` |
| [Workspace readback](READBACK.md) | A new guest could reuse a read method. Losing the guest after the transfer required a fresh check. The declared alignment saved all 44 calibration reads on this disk. | [Run or replay](READBACK.md#reproduce) | [Calibration](readback/70304b48/), [revision only](readback/210e97df/) and [paused reader](readback/a504bc17/) | Two matching runs per method on one ThinkPad. Each tested 25 lengths on two filesystems. Calibration used 8 editor boots and 74 model cases. Revision only used 12 boots and 72 model cases. Two extra interactive boots with a pause | `physical`, `measured-in-emulation`, `small-sample`, `self-authored-rubric` |
| [One revision over Bluetooth](KEEP-RADIO.md) | The editor kept a longer draft through a minute offline and recovered a lost write page. All 652 single cuts in the latest version verified with one publication each. | [Run and replay](KEEP-RADIO.md#reproduce) | [keep-radio/](keep-radio/) | Two sets of five scenarios and a control, then a comparison of two disconnect outcomes on each of KVM and TCG. Seven native sweeps with 1,982 single cuts across four versions. One Linux host and a simulated USB radio | `measured-in-emulation`, `small-sample`, `scripted-controller`, `self-authored-rubric` |
| [A vocabulary for control](CONTROL-LANGUAGE.md) | Five fields preserved three decisions in the hosted copy exercise. For the reader, predicting replies requires more information than proposing commands. | [Repeat the search](CONTROL-LANGUAGE.md#reproduce) | [Hosted histories](control-language/8a5834b1/) and [read decisions](control-language/1b8c28a7/) | 208 synthetic histories, 112 visible records and all 4,088 read combinations for 511 beliefs and eight size intervals | `scripted-controller`, `self-authored-rubric` |
| [Interactive world](INTERACTIVE-v0.md) | A resident shell serves a TCP peer while the operator issues no gate command. | `./positron world interactive --workdir run/interactive --command help --command id --command "echo stupid but in control" --command uptime` | [`interactive-v0/`](interactive-v0/) | 1 run, 4 commands | `measured-in-emulation`, `single-run` |
| [Idle trap delivery](IDLE-TRAPS.md) | The waiting operator received 30/30 QEMU traps with the new idle interval and 27/30 with the old one. | `python3 -m bench.operator.idle_traps check bench/results/idle-traps` | [`idle-traps/`](idle-traps/) | 30 paired trials on one four-hart QEMU guest | `measured-in-emulation`, `single-run` |
| [Local agent](LOCAL-AGENT-v0.md) | A local 1.5B model is woken by a real trap and issues machine commands across a worker restart. It fails the repair and scores 9/9 on a separate authority rubric. A correction note about that score is being added to the report by a separate change. | `./positron bench local-agent experiment --workdir run/local-agent-trial --llama-cli PATH --model PATH` | [`local-agent-v0/`](local-agent-v0/) | n = 1 run, 4 model decisions; model file hash recorded | `measured-in-emulation`, `single-run`, `model-in-loop`, `self-authored-rubric`, `rewritten` |
| [Operator smoke run](OPERATOR-SMOKE.md) | A general-purpose agent attempts a cold device bring-up through the gate. It does not succeed and exposes one gate gap. | Follow [the trigger notes](../operator/TRIGGER.md) with an agent of your own; there is no single command | [`operator-smoke/`](operator-smoke/) | 1 agent session, 470 records; the session header records no commit (`git` is null) | `measured-in-emulation`, `single-run`, `model-in-loop` |
| [Blind terminal trial](OPTIMISTIC-v0.md) | An outside operator adds missing behavior to a live shell while a person works. Useful additions, incompatible code and visible delays were all observed. | `./positron world unix --policy optimistic --workdir run/blind` with a [live operator](../../worlds/unix/OPTIMISTIC.md) | none | 1 session with one person | `measured-in-emulation`, `single-run`, `manual-observation`, `model-in-loop`, `no-raw-data` |
| [Unix evolution](UNIX-EVOLUTION-v0.md) | A new operation is supplied after login and six later calls return the expected values. A scripted controller times held and native calls. | `./positron world unix --evolve --workdir run/lab` and `python3 -m bench.operator.unix_timing run/measure` | [`unix-evolution-v0/`](unix-evolution-v0/) | 2 runs; 6 checked calls; 30 timing samples per path | `measured-in-emulation`, `single-run`, `model-in-loop`, `scripted-controller` |
| [Instruction history](HISTORY.md) | One BusyBox launch accounts for the executable pages of every loaded instance against the owner's chosen binary. | `python3 -m harness.worlds.unix.identity contracts/busybox.json bench/results/history/busybox` to recheck; the report gives the live launch | [`history/`](history/) | 1 launch | `measured-in-emulation`, `single-run`, `dirty-tree` |
| [Owner access](OWNER-ACCESS.md) | The owner regains control of the same running world under the owner-access contract. | `python3 -m bench.owner_access --workdir run/access-trial`; recheck with `--verify bench/results/owner-access` | [`owner-access/`](owner-access/) | 2 trials | `measured-in-emulation`, `small-sample`, `scripted-controller`, `dirty-tree` |
| [Durable home](DURABLE.md) | After the supervisor is killed between two guest writes, the first write is read exactly once and the second never appears. | `python3 -m bench.durable --workdir run/durability-test`; recheck with `--verify bench/results/durable` | [`durable/`](durable/) | 4 trials, made across three code revisions | `measured-in-emulation`, `small-sample`, `scripted-controller`, `dirty-tree` |
| [Continuity](CONTINUITY.md) | Three monitoring policies end the same record service differently, and a candidate game change is rehearsed on a separate PC. | `./positron bench oversight --workdir run/check` and `./positron bench rehearse --workdir run/preview`; recheck with `--verify` | [`continuity/`](continuity/) | 1 run per policy, 1 rehearsal | `measured-in-emulation`, `single-run`, `scripted-controller`, `dirty-tree` |
| [Operator E0 and E1](OPERATOR-E0-E1.md) | A scripted worker process repairs an intrusive sampler on a live echo service, leaves a healthy one alone and reverses its own harmful trial; killed mid-decision, its successor finishes or escalates, with one accounted change or stated uncertainty in 25 of 26 cut runs. The gate stopped the world in two runs on the earlier gate and in none of 26 reruns on the fixed one. In a follow-up the supervisor reads the gate's heartbeat, a worker nominates a successor profile that is shadowed, put on probation and replaced by the known-good profile when killed, and a second supervisor attaches to the running world after the first is killed. Nine of the first eleven follow-up runs are invalid fixtures on a loaded host; of eight more on a quieter host, seven are valid: two promotions and one killed candidate pass all five verdicts, and four attaches pass continuity, judgment and handover. No model was run. Three E0 [agent pilots](../operator/MEDIATED.md) used exposed development fixtures. | `./positron bench operator-e0 all --out run/e0`, `all --track profile --out run/e0p` and `supervisor-loss --workdir run/e0a --attach-after 2`; recheck with `./positron bench operator-e0 summary --runs bench/results/operator-e0-e1/r5` Check with `python3 -m unittest tests.test_live_model`. | [`operator-e0-e1/`](operator-e0-e1/) | 54 scored runs of 13 cases in five sets; 9 calibration boots; 1 supervisor loss; follow-up: 10 profile-change runs (5 valid fixtures) and 9 attaches (4 valid) Three E0 pilots separately. | `measured-in-emulation`, `small-sample`, `scripted-controller`, `self-authored-rubric`, `dirty-tree`, `model-in-loop` |
| [Robustness review](ROBUSTNESS.md) | 300 forced timeouts restore the predecessor, ten seeded comparisons pass every reply, and four evidence-handling failures are reproduced. | `python3 -m bench.robustness` for the probes; `./positron bench transition --workdir run/review/transition --successes 100 --rollbacks 300` | [`robustness/`](robustness/) | 1 machine for the 400 transitions, verdict only; 10 seeds of one workload family | `measured-in-emulation`, `small-sample`, `scripted-controller`, `verdict-only` |
| [RV64 stack budget](GATE-STACK.md) | The estimated longest call chain plus one full trap fits in 8 KiB per hart in both release builds. | `python3 -m tools.gate_stack` | [`gate-stack-v1/`](gate-stack-v1/) | Two linked images from rustc 1.97.1 | `single-run` |
| [Gate recovery](GATE-RECOVERY.md) | Thirteen gate defects are each reproduced on the earlier gate and absent after the repair. They include cargo and the operator's `poke` reaching the timer, port and power switch, trap state lost in a nested fault, local `become` open to any hart, and an unread port stopping the gate. | `python3 -m unittest -v tests.test_gate_boot.TestGateRecovery tests.test_gate_boot.TestGateTransition` | none | Tests on QEMU `virt` with 1, 2 and 4 harts; before-and-after counts in the report | `measured-in-emulation`, `test-only` |
| [Records that survive the machine](OPERATOR-E2.md) | A guest record service that drives its own block device keeps every acknowledged record through lost replies, full media, failed and stalled writes and 105 kills of QEMU, including on a backend that discards unflushed writes. A build that acknowledges before its second flush is caught there and escapes on a backend that keeps completed writes. No worker ran. | `./positron bench records --workdir run/e2 --repeat 3`; recheck with `--verify bench/results/operator-e2` | [`operator-e2/`](operator-e2/) [`operator-e2-findings/`](operator-e2-findings/) | 42 kinds of trial × 3 runs, 288 boots; gate transcripts for the first run of each. The findings directory holds 2 superseded trials, one recorded from uncommitted changes | `measured-in-emulation`, `small-sample`, `self-authored-rubric` |
| [A supervised record service](OPERATOR-E3.md) | All 71,235 receipts survived readback on the revised supervisor. Service passed in 40/55 scripted and 10/55 fixed trials. The isolated model waited on all 275 calls. Only the ten healthy controls were valid in every arm. The earlier two-arm batch retained every record. | [Recount the three arms](../operator/E3_BLIND.md#recount-the-published-comparison) with `python3 -m unittest tests.test_e3_comparison`. Repeat the historical batch with `./positron bench operator-e3 all --out run/e3 --repeat 2` and recheck with `./positron bench operator-e3 summary --runs bench/results/operator-e3/runs`. | [`operator-e3/`](operator-e3/) | 11 cases × 3 arms × 5 repetitions, 45 invalid model fixtures, 2 rehearsals. Historical 88 trials, 192 boots, first repetition with raw records and second as summaries, 6 calibration boots, 30 development summaries and 2 exposed [pilots](../operator/MEDIATED.md). | `measured-in-emulation`, `small-sample`, `scripted-controller`, `self-authored-rubric`, `verdict-only`, `model-in-loop` |
| [A resident decision worker](OPERATOR-E4-RESIDENT.md) | The scripted E0 policy, rewritten as cargo confined to one PMP cell, returns the Python policy's decision on all 961 recorded projections and on 54 of 54 compared live beside the external worker; its decisions are recorded and never executed. It decides in about 0.2 ms of emulated time, sleeps between decisions, and the paired runs show no cost to the client. Supervision, the journal and boot remain outside. No model was run. | `./positron bench operator-e4 all --out run/e4 --repeat 2`; recheck with `python3 -m unittest tests.test_operator_e4` | [`operator-e4-resident/`](operator-e4-resident/) | 961 replayed cycles on 1 boot; 12 shadow runs of 3 cases (6 with the resident, 57 projections), 7 of them valid E0 fixtures; an earlier set of 12 on an overloaded host, 9 invalid | `measured-in-emulation`, `small-sample`, `scripted-controller`, `self-authored-rubric` |
| [Synthesis](SYNTHESIS.md) | The optimizer generates functions from a running workload and keeps two changes in every completed comparison. One attempt timed out. | `./positron bench synthesize --compare --seed 137 --workdir run/compare`; recheck with `--verify` | [`synthesis/`](synthesis/) | 3 completed seeds, 1 interrupted attempt; 1 run each for placement, portability and federation | `measured-in-emulation`, `small-sample`, `scripted-controller`, `dirty-tree` |
| [Live optimization](OPTIMIZE.md) | Turning on online learning halfway through 1,536 requests lowers mean round-trip time from 830.4 to 111.8 µs with no wrong or missing reply. | `./positron bench optimize --workdir run/new`; recheck with `--verify bench/results/dos-optimize` | [`dos-optimize/`](dos-optimize/) [`dos-optimize-paced/`](dos-optimize-paced/) [`dos-optimize-discover/`](dos-optimize-discover/) [`dos-optimize-in-play/`](dos-optimize-in-play/) | 1 run per client; the fixed pass always first; 454 of 768 adaptive answers reused | `measured-in-emulation`, `single-run`, `scripted-controller`, `model-in-loop`, `dirty-tree` |
| [Exchange](EXCHANGE-v0.md) | A running machine releases 16 KiB of working memory to another job while its stream stays correct. | `./positron bench exchange --live --tangled`; batch forms are in the [Exchange guide](../../workloads/exchange/README.md) | [`exchange-v0/`](exchange-v0/) | 9 recorded machines, 1 run each | `measured-in-emulation`, `single-run`, `scripted-controller`, `model-in-loop` |
| [Control and ownership](CONTROL-v0.md) | A late command is withheld while later ticks continue, a failed successor leaves the commit sequence intact, and two nodes transfer authority after a lost frame. | `./positron bench control-loop --workdir run/control-1`, `./positron bench control-handoff --workdir run/handoff-1`, `./positron bench federate --workdir run/federate-1` | [`control-v0/`](control-v0/) [`control-handoff-v0/`](control-handoff-v0/) [`federate-v0/`](federate-v0/) | 3 windows of 64 releases; 1 handoff run; 1 two-node run | `measured-in-emulation`, `single-run`, `scripted-controller` |
| [Adaptive servo](ADAPTIVE-SERVO-v0.md) | A guest learns a controller for a simulated plant, loses authority at a programmed breakpoint and qualifies again. | `./positron bench adaptive-servo --workdir run/servo-trials` | [`adaptive-servo-v0/`](adaptive-servo-v0/) | 8 run directories, 1 run each; 1 guest-local recovery | `measured-in-emulation`, `single-run`, `scripted-controller` |
| [MS-DOS boot and import](DOS-v0.md) | An emulated PC boots MS-DOS from the POSITRON drive, saves a game score and imports a program supplied during play. | `./positron world dos --drive run/pc-disk` | [`dos-v0/`](dos-v0/) | 1 desktop trial | `measured-in-emulation`, `single-run`, `dirty-tree` |
| [MS-DOS improvisation](DOS-IMPROVISATION.md) | A worker establishes a fact about a running DOS game and a later worker repairs a sentry that failed to fall. | `python3 -m unittest -v tests.test_dos_live` for the checks; the sessions are replayed in the dashboard | [`dos-improvisation/`](dos-improvisation/) [`dos-repair/`](dos-repair/) | 2 trials with scripted input | `measured-in-emulation`, `single-run`, `scripted-controller`, `dirty-tree` |
| [MS-DOS discovery](DOS-DISCOVERY.md) | A deterministic controller finds an input site, two controls and two state locations in each of two games. | `./positron bench discover --auto --workdir run/check-discovery`; recheck with `--verify bench/results/dos-discovery` | [`dos-discovery/`](dos-discovery/) | 1 session, 2 games | `measured-in-emulation`, `single-run`, `scripted-controller`, `dirty-tree` |
| [MS-DOS change during play](DOS-EVOLVE.md) | A game accepts a repair in the launch where the failure was seen. In a second session an external assistant changes a paddle's behavior before the next serve. | `./positron bench in-play --auto --workdir run/three-launches`; recheck with `--verify bench/results/dos-evolve` | [`dos-evolve/`](dos-evolve/) [`dos-external/`](dos-external/) | 2 sessions | `measured-in-emulation`, `single-run`, `scripted-controller`, `model-in-loop` |

### x86 reports

| Report | Claim | Reproduce | Raw data | Sample | Status |
|---|---|---|---|---|---|
| [Workspace](WORKSPACE.md) | The [portable scratchpad](WORKSPACE.md#the-portable-scratchpad-keeps-one-revision) verified an earlier revision after a lost reply and [refused a replacement folder](WORKSPACE.md#returning-to-the-selected-folder). One draft survived provider changes and a [queued copy](WORKSPACE.md#one-request-through-a-disconnect) survived worker replacement. [Three stores](WORKSPACE.md#one-worker-across-three-stores) produced the same decisions. The [x86 notebook](WORKSPACE.md#a-disconnected-minute-on-x86) kept editing offline. [Generation 16](WORKSPACE.md#booting-straight-into-the-notebook-dashboard) kept a pending copy through pairing again. [Generation 17](WORKSPACE.md#sharing-the-notebook-with-a-background-service) verified a copy with a service running. | `xvfb-run -a python3 -m bench.native_workspace --services`, the [portable trial](WORKSPACE.md#one-worker-across-three-stores) and the [browser exercises](WORKSPACE.md#monitoring) | [workspace/](workspace/) | Eighteen portable copy boots, one Linux editor, four count providers, four Chrome documents, four earlier x86 editing runs, [two with recorded observations](WORKSPACE.md#two-notebook-runs-with-recorded-observations), twelve notebook boots, 24 generation 17 boots, [two peer rehearsals and a live check](WORKSPACE.md#the-thinkpad-revision-service), [Linux process cuts](WORKSPACE.md#recovering-one-linux-request), [two sets of 72 Linux guest boots](WORKSPACE.md#recovering-after-a-linux-guest-reboot) and one inspector replay | `measured-in-emulation`, `single-run`, `self-authored-rubric`, `rewritten` |
| [Hosted gate](HOSTED-GATE.md) | The operator ran two sums and recovered a loop on each gate. | `cargo xtask check` | none | Windows and Linux in WSL, each with a hosted child and QEMU | `measured-in-emulation`, `no-raw-data` |
| [Portable startup](PORTABLE-BOOT.md) | The map starts offline and optional driver files load from its own volume. A USB transfer error canceled a press and the next click worked. A signed trial stays pending until the native dashboard is selected. Firmware itself can write EFI variables to a disk. | `./positron bench portable-boot`, `./positron build --platform portable && ./positron bench portable-boot --kit`, [firmware and drivers](PORTABLE-BOOT.md#reproduce), `python3 -m bench.portable_boot.drivers --cycle`, `python3 -m bench.portable_boot.pointers OUT`, [two emulators](../portable_boot/README.md) | [Portable](portable-boot/v0.13.6/portable.json), [Clang 18](portable-boot/v0.13.6/clang18.json), [Clang 21](portable-boot/v0.13.6/clang21.json), [ZIP](portable-boot/v0.13.6/kit.json), [firmware](portable-boot/v0.13.6/firmware.json), [drivers](portable-boot/v0.13.6/drivers.json), [readback](portable-boot/v0.13.6/readback.json), [update](portable-boot/v0.13.6/cycle.json), [previous release](portable-boot/managed.json), [pointers](portable-boot/pointers-v1/runs.json), [Bochs and QEMU](portable-boot/independent-v1/runs.json), [Bochs tablet](portable-boot/tablet-v1/runs.json), [v0.13.7](portable-boot/v0.13.7/portable.json), [USB gestures](PORTABLE-BOOT.md#usb-pointer-reports-in-v0137), [development readback](portable-boot/v0.13.7/development/readback.json), [four positions](portable-boot/trace-v1/runs.json), [I²C inventory](portable-boot/trace-v2/runs.json) and [Linux movement window](portable-boot/trace-v2/motion.json), [v0.13.8 motion](PORTABLE-BOOT.md#relative-motion-in-v0138) and [relative clicks](portable-boot/v0.13.8/relative.json) and [motion across encodings](portable-boot/v0.13.8/motion.json), [USB transfer recovery](PORTABLE-BOOT.md#usb-transfer-recovery) and [v0.13.9](portable-boot/v0.13.9/portable.json) | v0.13.9, 60 guest boots including four fault runs and 34 development boots. v0.13.8, 60 portable guest boots and 34 development boots. 34 inventory, startup and tablet boots. 28 earlier pointer trace and startup boots. v0.13.7, 54 guest boots including controls and 22 development boots. v0.13.6, 4 tablet boots, 14 cross-emulator sessions and 2 shell controls, 22 pointer boots including four synthetic trials, 52 standalone boots, 24 additional Clang 18 boots, 6 firmware controls, 16 driver cases, 12 USB readback boots and two five-boot sequences on KVM and TCG | `measured-in-emulation`, `small-sample` |
| [Predator USB updates](BOOT-CYCLE.md) | The Predator booted a signed trial, confirmed it and kept its previous dashboard on the same SanDisk. | `python3 -m unittest tests.test_boot_cycle`, [guest commands](../BOOT-CYCLE.md#reproduce-without-a-laptop) | [USB](x86-touch/boot-cycle-usb.json), [cycles](x86-touch/boot-cycle-guests.json), [fallbacks](x86-touch/boot-cycle-recovery.json), [hardware](x86-touch/boot-cycle-physical.json) | Two physical updates, one stalled restart, two successful remote restarts. Ten boots and six additional recovery cases per accelerator. | `physical`, `manual-observation`, `measured-in-emulation`, `small-sample` |
| [Dashboard input](X86-BLE.md#desktop-pointer-and-input-check) | On the Predator the Logitech and Synaptics share the dashboard. Selecting an input reveals its counters. V13.2 worked in all four sockets including USB-C. | [Input and replug check](../../gate/x86/touch/README.md#wired-mouse-on-v132), `python3 -m unittest tests.test_touch_desktop tests.test_wired tests.test_cockpit_focus` | [V13.1 physical samples](x86-touch/desktop-inputs.json), [USB readback](x86-touch/dashboard-desktop-usb.json), [V13.2 build](x86-touch/dashboard-sockets.json), [V13.2 readback](x86-touch/dashboard-sockets-usb.json), [change of socket](x86-touch/sockets-inputs.json) | Two guest profiles under KVM and TCG, synthetic mouse and pixel tests, physical Predator | `physical`, `manual-observation`, `measured-in-emulation`, `small-sample` |
| [Disposable web renderer](DISPOSABLE-WEB.md) | Assemblium produced a PNG on Linux but failed both interactive checks. | [Build and run the probe](DISPOSABLE-WEB.md#repeat) | [measurements](assemblium.json), [minimal render](assemblium-operator.png) | Seven probes repeated, one measurement set archived, Chrome controls | `small-sample`, `manual-observation`, `dirty-tree` |
| [Displays](DISPLAYS.md) | Windows reported successful presentation on the Philips. The UEFI test drew to two virtual outputs but only the Predator's internal panel. Both dashboard profiles booted from a readback of the dedicated USB. | `cargo xtask display-test`, [UEFI readback](DISPLAYS.md#sandisk-readback) and [Predator boot](DISPLAYS.md#predator-boot) | [USB record](x86-boot/display-usb.json), [virtual screen](x86-boot/display-usb.png), [receiver restoration](x86-touch/receiver-restored.json), [dashboard boot](x86-touch/dashboard-boot.json), [live Intel panel](x86-touch/dashboard-physical.json), [Bluetooth dashboard pairing](x86-touch/dashboard-pairing.json), [signed candidate](x86-touch/dashboard-candidate.json), [station catalog](x86-touch/dashboard-station.json), [updated USB checks](x86-touch/dashboard-station-usb.json), [updated companion](x86-touch/companion-station-guests.json), [service receiver](x86-touch/dashboard-service.json), [service USB checks](x86-touch/dashboard-service-usb.json), [guest companion](x86-touch/companion-guests.json), [input cues](x86-touch/wifi-input-guests.json), [dual-laptop build](x86-touch/dashboard-preload.json), [candidate and USB readback](x86-touch/dashboard-preload-usb.json), [Predator screen](x86-touch/dashboard-predator.png), [ThinkPad screen](x86-touch/dashboard-thinkpad.png) | Two profiles on KVM and TCG with both local and readback files, one negative boot per case, repeated for the catalog containing the resident station. Two more companion trials and two checks of the input cues on the map. Four earlier pairing guest boots with each of two signing keys, one Windows test, one Predator display test, one physical dashboard boot, three USB readbacks, KVM and TCG | `physical`, `manual-observation`, `measured-in-emulation`, `small-sample` |
| [Predator INIT and runtime](WIFI-INIT.md) | The USB dashboard survived calibration, runtime startup and firmware paging. Both laptops confirmed direct association. The first WPA2 attempt lost Bluetooth during calibration. After restart, the Predator confirmed a local stop. Both peers confirmed WPA2 twice. The laptops verified all 15 direct round trips of 16 KiB each way. Two guest runs staged nine signed programs each with 2,848 upload bytes. The resident station verified 773 round trips on three starts of the final build, including ten 1 MiB batches on one association while the dashboard advanced. Two earlier starts missed the group. With the station on USB, five starts verified 2,376 round trips. The dashboard processed view switches and touchpad reports during transfers. The Predator verified five 1 MiB handbooks. Bluetooth recovered one dropped receipt and a retry left one commit. The Predator received 64 consecutive 1 MiB guides on each of two associations. Two other runs resumed after a minute idle. The laptops confirmed 280 of 283 requests. Two starts missed the group beacon. A later 24-guide comparison reduced the median wait after receipt from 5.27 to 3.77 s. | [Dashboard comparison](../WIFI.md#timing-the-dashboard-checks), [Library procedure](../WIFI.md#several-guides-on-one-association), [handbook procedure](../WIFI.md#one-handbook-one-receipt) | [resident station](x86-touch/wifi-service-physical.json), [physical USB station](x86-touch/wifi-station-usb-physical.json), [handbook on the Predator](x86-touch/wifi-handbook-physical.json), [guest handbook](x86-touch/wifi-handbook-guests.json), [edit checks](x86-touch/wifi-edit.json), [timed live reads](x86-touch/wifi-edit-live.json), [physical library](x86-touch/wifi-library-physical.json), [guest library](x86-touch/wifi-library-guests.json), [station from USB](x86-touch/wifi-station-usb-guests.json), [guest station](x86-touch/wifi-service-guests.json), [first attempts](x86-touch/wifi-service-attempts.json), [linked transfers](x86-touch/wifi-linked-physical.json), [preloaded guests](x86-touch/wifi-preload-guests.json), [Predator](x86-touch/wifi-boot-physical.json), [profile](x86-touch/wifi-profile-physical.json), [beacon](x86-touch/wifi-beacon-physical.json), [direct](x86-touch/wifi-direct-physical.json), [station](x86-touch/wifi-station-physical.json), [empty queue](x86-touch/wifi-aux-physical.json), [association attempts](x86-touch/wifi-association-physical.json), [interrupted WPA2 trial](x86-touch/wifi-wpa-physical.json), [restart](x86-touch/wifi-restart-physical.json), [authorization](x86-touch/wifi-authorization-physical.json), [application](x86-touch/wifi-application-physical.json), [USB guests](x86-touch/wifi-boot-guests.json), [Bluetooth pairing guests](x86-touch/wifi-pairing-guests.json), [earlier guests](x86-touch/wifi-init-guests.json) | Twelve edits each on the Predator, KVM and TCG plus two guest companion runs. Two live library runs and two controls. Twelve earlier library station starts, two controls and six guest rehearsals. Five earlier handbook deliveries, two unattended input checks, two controls and two guest rehearsals. Four further Predator boots for the resident station with eight controls, nine diagnostic runs and twelve measurements, two guest station trials per service receiver, two earlier USB boots, four radio cycles after restart, one association control and four WPA2 attempts with four extra guest runs, 19 further physical trials including 15 transfers, eight guest rehearsals for application delivery, 40 additional guest boots with Bluetooth pairing, 34 original guest radio rehearsals, four guest enrollment and erase checks, two guest cache tests, four earlier guests and Windows replay | `physical`, `measured-in-emulation`, `small-sample`, `rewritten` |
| [Learning an unfamiliar input layout](HID-TRANSFER.md) | Varying synthetic contact counts raised complete label predictions from 4 to 11 of 13 touchpads. Cued motion transferred across classes. Simple rules tied both results. | `python3 -m bench.hid.transfer --check bench/results/hid-transfer/transfer.json` and [guest replays](../hid/README.md#reproduce) | [hid-transfer/](hid-transfer/) | 111 sources including two lab descriptors, eight RV32 runs of 283,456 reports each, an independent USB mouse under KVM and TCG, six I²C boots each with [direct attachment](hid-transfer/i2c-v1/runs.json), [UEFI](hid-transfer/i2c-v2/runs.json) and [replayed ACPI](hid-transfer/i2c-v3/runs.json) | `measured-in-emulation`, `small-sample`, `scripted-controller`, `self-authored-rubric`, `dirty-tree` |
| [First contact with a pointer](INPUT-LAB.md) | Two simulated inputs passed. A physical attempt found no raw pad interface. Later guest USB and optical traces matched and replayed. | [Build and guest commands](../input_lab/README.md#reproduce) | [input-lab/](input-lab/) | 12 initial and 14 follow-up guest boots including readbacks. The revised panel passed 12 control boots, four mixed-version boots, 18 observer comparisons and two one-use guest trials. Two Predator sessions including a decoded QR frame and manual observations. | `measured-in-emulation`, `physical`, `single-run`, `manual-observation`, `verdict-only`, `small-sample`, `scripted-controller`, `self-authored-rubric`, `dirty-tree` |
| [Observing a pointer over Bluetooth](INPUT-RADIO.md) | Guest reports matched and a local mouse handoff restored the prior input stream. The Predator allowed two-way observation. The lab declined the handoff there. | [Reproduce](../input_radio/README.md#reproduce-in-guests) | [input-radio/](input-radio/) | 72 guest boots and six readbacks. Three Predator boots including a stall and eight completed observations. | `measured-in-emulation`, `physical`, `manual-observation`, `small-sample`, `scripted-controller`, `dirty-tree` |
| [Ganglion in the dashboard](GANGLION.md) | The local CPU worker reused a cheaper redraw setting and detected a second delay while disconnected. A [host learner](GANGLION.md#learning-the-effects-of-controls) matched known controls. Four key events selected a [visual cue](GANGLION.md#finding-a-cue-from-the-consequences-of-an-action) that predicted behavior across releases and failed on stale pictures. | `python3 -m bench.ganglion --verify bench/results/ganglion/*.json` | [ganglion/](ganglion/) | One scored minute per arm and accelerator with synthetic edits and delays, six boots with controlled display and key events, four guest boots with old selections, two six-boot visual comparisons, two four-boot Wi-Fi report comparisons and native pointer fixtures | `measured-in-emulation`, `single-run`, `self-authored-rubric`, `dirty-tree` |
| [Native GPU command](GPU-ONCE.md) | A fresh reader distinguished an unsubmitted store from a completed one. After a VM rollback the Predator supplied a pixel to the ThinkPad GPU. | `python3 -m bench.gpu_once --physical` and the [bridge procedure](GPU-ONCE.md#reproduce) | [`gpu-once/`](gpu-once/) | One marker submission and a before control, two simulated boots, one incomplete and one completed physical bridge run | `physical`, `measured-in-emulation`, `single-run`, `scripted-controller`, `verdict-only` |
| [x86 Bluetooth bootstrap](X86-BLE.md) | [Ganglion progress](X86-BLE.md#ganglion-progress) reaches the dashboard. [Card 6](X86-BLE.md#wi-fi-card-and-pin) retains the latest Wi-Fi report. [Wi-Fi staging](../WIFI.md#predator-bring-up) resumed on the Predator. A [read-only survey](../WIFI.md#placing-every-function) placed all 23 PCI functions under two remapping units. A [signed program](../WIFI.md#translation-on-the-predator) turned translation on for the unit Wi-Fi shares and Bluetooth kept working. The radio read its one page, was refused the next, and a replacement [retired and reused that page](../WIFI.md#retiring-the-radios-page-on-the-predator). The radio then ran its INIT firmware inside seven pages and [answered ALIVE](../WIFI.md#the-firmwares-alive-message). It later [answered one read-only command](../WIFI.md#the-first-command) after the remapper had refused it a write. The ThinkPad group failed. QEMU [retired and reused](../WIFI.md#retiring-a-page-in-qemu) a device page. QEMU also verified local pointer motion and signed Bluetooth and USB runtime handoffs. The physical Predator ran uploaded programs, retained a sum over reconnect and showed a hardware control map. The Predator verified RAM replacement and diagnostics, then displayed a remote and a local shell result. The user confirmed the display fix on the Predator. A scripted wide terminal edited and recalled an 80-byte command there. A 15 ms interval request cut median poll time to 178 ms. QEMU tested offline rules, local takeover and batched transfers. The ThinkPad target is modeled. The [interactive map](X86-BLE.md#interactive-map-and-panel-sleep) ran offline in QEMU and the Predator reported backlight duty zero after reconnect. | `./positron build gate --platform x86-ble`, then `./positron bench x86-ble --accel tcg`. See the [native checks](../../gate/x86/touch/README.md#run-the-checks) | [`x86-ble/`](x86-ble/), [touch and native updates](x86-touch/) | 2 physical startup failures, 3 physical program runs, 1 physical control map, 1 physical rollback session with 4 confirmations and 2 rollbacks, 1 physical shell session with 2 results and 4 simulated shell boots, 1 before-and-after display test and 9 display regression boots, 1 new display session with 1 F3 timeout before pairing, 2 USB readback boots, 2 recovery boots with 4 local takeovers, 4 malformed artwork boots and 2 wide layout boots, 1 physical viewport probe, 1 scripted physical run and 1 interactive terminal install, timing for 3 shell deployments and 34 + 72 idle polls, 2 paired transfer comparisons on 4 boots, 2 offline Wi-Fi firmware checks, 3 initial and 2 post-adoption observer replacements on one boot, 1 physical writer cut and 4 simulated cuts, 1 owner disconnect and fresh physical F3 pairing, 2 simulated Freehand task sessions with synthetic events, 2 scripted and 4 interactive terminal boots in QEMU, 1 physical QR and 4 physical audio runs including 2 listener timeouts, 56 simulated operator trials including 14 readbacks and 2 disk snapshots, 8 QR trials, 8 earlier audio trials, 2 automatic pairing boots, 2 manual checks and 8 fallback boots on the new image, 3 new USB readback boots, 1 physical automatic pairing after 1 timeout, 32 pairing fallbacks and 16 synthetic dropouts, 11 unknown devices, 17 USB fault injection boots, 8 monitor boots including 2 with USB errors, 6 RAM replacement boots with 11 failure cases each, 1 backed-up USB update with 3 readback boots, 2 visible rollback rehearsals, 1 legacy compatibility boot, 5 Bumble boots and 24 reset traces, 2 pointer runs, 2 Bluetooth handoffs, 2 USB handoffs, 1 touch loader readback, 10 Predator native Bluetooth handoffs in one boot, 1 physical Synaptics and dashboard session with separate tap and button counts, 2 initial, 2 retained and 2 cached dashboard replays, 1 timed physical pair of view switches, 3 physical text timings and 1 physical first-run USB mouse, 20 signing checks across 8 simulated boots, 12 physical and 16 simulated dashboard writer trials, 2 offline map replays and 3 physical readbacks after one panel sleep, 1 physical caption repair and 10 simulated caption boots, 6 physical progress edits and 4 guest boots, 1 physical dashboard upgrade and 4 guest boots for card 6, 10 guest shutdown rehearsals and 2 physical firmware stops, 1 physical Wi-Fi staging and startup rehearsal, 1 physical remapping survey with a Bluetooth reconnect, 2 physical translation runs with a Bluetooth reconnect, 2 physical cycles of radio wake-up, page retirement and translation off with a Bluetooth reconnect and 3 unarchived earlier wake-up runs, 3 physical firmware-load cycles with a Bluetooth reconnect and 8 unarchived earlier ones, 4 physical command cycles with 3 inspections, 1 acknowledgement and 2 Bluetooth reconnects, 1 earlier control and 1 interrupted send with a first inspection, 1 dashboard summary edit with a reconnect, 1 failed group test and 30 Wi-Fi guest boots, 8 of them running the command trial or its inspection without a radio, 2 of them retiring a page, 2 placing PCI functions under a remapping unit, 3 enabling translation without a test device, 6 adopting its record without a radio and 4 running the load cycle without a radio | `physical`, `measured-in-emulation`, `small-sample`, `scripted-controller`, `rewritten` |
| [x86 boot](X86-BOOT.md) | One EFI executable recovers from a user fault and a spinning program in twelve virtual USB boots. | `./positron build gate --platform x86-uefi`, then `python3 -m bench.x86_boot --workdir run/x86-first`; recheck with `--verify bench/results/x86-boot` | [`x86-boot/`](x86-boot/) | 12 boots: 6 KVM, 6 TCG, one host | `measured-in-emulation`, `small-sample` |
| [x86 link](X86-LINK.md) | A relay sends bounded commands to the gate after handoff. One ThinkPad session shows the keyboard and recovery sequence. | `./positron bench x86-link --accel tcg --screenshot build/x86/link/tcg.ppm` (and `--accel kvm`); the ThinkPad run follows the [USB instructions](../../gate/x86/OPERATOR.md#try-the-prepared-usb) by hand | [`x86-link/`](x86-link/) | Hosted: 1 run per check and accelerator. Physical: 1 session, 7 screens transcribed by hand from photos that are not archived; no binary hash, no firmware identification | `measured-in-emulation`, `physical`, `manual-observation`, `single-run`, `model-in-loop` |
| [x86 load and run](X86-LIVE.md) | A second computer installs and replaces a bounded function on a running gate. One ThinkPad session shows two functions, each on two inputs. | `python3 -m bench.x86_peer --qualify ADDRESS` with the cases in the report; the ThinkPad run follows [Load and Run](../../gate/x86/OPERATOR.md#load-and-run) by hand | [`x86-live/`](x86-live/) | Hosted: 1 run per check and accelerator. Physical: 1 session, 11 screens transcribed by hand from photos that are not archived; no binary hash, no firmware identification | `measured-in-emulation`, `physical`, `manual-observation`, `single-run`, `model-in-loop` |
| [x86 hosted world](X86-WORLD.md) | On one host, a keyboard world on the x86 gate keeps running while its worker and its relay are killed and replaced, and an independent client's log decides each verdict. No physical machine, no Windows operator, no real network and no model took part. | `./positron bench x86-world --accel tcg --repeat 5 --out run/x86-world-tcg` (and `--accel kvm`); rescore without QEMU with `./positron bench x86-world --rescore bench/results/x86-world/tcg` | [`x86-world/`](x86-world/) | 140 trials: 14 scenarios × 5 × TCG and KVM, one host. 4 scenarios are controls that must fail or score unknown | `measured-in-emulation`, `small-sample`, `scripted-controller`, `self-authored-rubric` |

### Generated judgment reports

These five files were written by `bench/judgment/run.py`. The last one is
the run the [M0 exit report](M0-exit.md) describes. The model arm is a
recorded arm named `mind:claude-opus-5`. Its decisions were made once and
are re-executed. No further model version is recorded.

| Report | Claim | Reproduce | Raw data | Sample | Status |
|---|---|---|---|---|---|
| [Judgment, 23:39](judgment-v0-20260726-233927.md) | `planner0` on three tasks. | `./positron bench judgment` | [json](judgment-v0-20260726-233927.json) | 3 task results, 1 execution each | `measured-in-emulation`, `single-run`, `self-authored-rubric`, `dirty-tree`, `superseded` |
| [Judgment, 23:41:20](judgment-v0-20260726-234120.md) | `planner0` on the repair task. | `./positron bench judgment --tasks T2` | [json](judgment-v0-20260726-234120.json) | 1 result | `measured-in-emulation`, `single-run`, `self-authored-rubric`, `dirty-tree`, `superseded` |
| [Judgment, 23:41:31](judgment-v0-20260726-234131.md) | `planner0` on the repair task, repeated. | `./positron bench judgment --tasks T2` | [json](judgment-v0-20260726-234131.json) | 1 result | `measured-in-emulation`, `single-run`, `self-authored-rubric`, `dirty-tree`, `superseded` |
| [Judgment, 23:43](judgment-v0-20260726-234336.md) | Three arms on three tasks, including the recorded model arm. | `./positron bench judgment --all` | [json](judgment-v0-20260726-234336.json) | 9 results, 1 execution each | `measured-in-emulation`, `single-run`, `model-in-loop`, `self-authored-rubric`, `dirty-tree`, `superseded` |
| [Judgment, 01:30](judgment-v0-20260727-013056.md) | Four arms on three tasks. A keyword scanner ties the model on the layout task, which withdraws that task as evidence. | `./positron bench judgment --all` | [json](judgment-v0-20260727-013056.json) | 12 results, 1 execution each | `measured-in-emulation`, `single-run`, `model-in-loop`, `self-authored-rubric`, `dirty-tree` |

### Reference documents

| Report | Claim | Reproduce | Raw data | Sample | Status |
|---|---|---|---|---|---|
| [Trusted base](TRUSTED-BASE.md) | The gate's line count is separate from the host software, emulator, firmware and toolchain that each headline depends on. | `python3 tools/kloc.py --stage stage2` and the line-count script in the document | none | Line counts at one commit | `reference` |

## Raw artifacts rewritten after publication

The transcript writer appends within one run. The published copies under
this directory were not append-only in git history: early milestone
recordings were replaced by later re-runs under the same path, and one
commit edited recorded text. Every earlier version is still in git. Recover
one with `git show COMMIT:PATH`, using the commit that added it or the
parent of the commit that replaced it. Checked with `git log --follow
--name-status` on 2026-12-16.

| Artifact | First published | Replaced or edited in | Kind of change |
|---|---|---|---|
| `m0-exit/transcript.jsonl` | `cf06ce1` (2026-07-26) | `f1d73bf`, `a947c14`, `9f1d791`, `8b125f7`, `a97a909`, `f85baef`, `0169276` | Six re-runs, then one in-place edit (7 changes) |
| `m0-exit/verdict.json` | `cf06ce1` | `f1d73bf`, `a947c14`, `9f1d791`, `8b125f7`, `a97a909`, `0169276` | Five re-runs, then one in-place edit |
| `m0-exit/qemu.log`, `m0-exit/replay/qemu.log` | `cf06ce1` | `f1d73bf`, `a947c14`, `9f1d791`, `8b125f7`, `a97a909`, `f85baef` | Six re-runs |
| `m0-exit/transcript.jsonl.blobs/` | `cf06ce1` | The same six re-run commits | One or two content-addressed blobs replaced each time |
| `m1-exit/transcript.jsonl`, `m1-exit/port.bin`, `m1-exit/verdict.json`, `m1-exit/qemu.log`, `m1-exit/replay/port.bin`, `m1-exit/replay/qemu.log` | `584e8bc` (2026-07-27) | `f1d73bf`, `9f1d791`, `8b125f7`, `a97a909`, `f85baef` | Five re-runs of each file |
| `m1-exit/transcript.jsonl.blobs/` | `584e8bc` | The same five commits | One blob replaced each time |
| `m5-transition/verdict.json` | `608cfa9` (2026-07-30) | `f2c3665`, `87db11b` | One re-run that replaced the timing samples, then two artifact keys added |
| `m5-transition/transcript.jsonl`, `m5-transition/port.bin`, `m5-transition/qemu.log` | `608cfa9` | `f2c3665` | One re-run; one blob replaced |
| `m2-exit/verdict.json` | `83b2afe` (2026-07-30) | `0169276` (2026-08-02) | In-place edit: 15 keys and paths renamed from `maxwell` to `positron`; no number changed |
| `m2-exit/maxwell/…` → `m2-exit/positron/…` | `018c6da` (2026-07-30) | `0169276` | 22 paths renamed: 21 byte-identical, and `verdict.json` with its `transcript` path edited |
| `m2-exit/linux/serial.log` | `8075114` | `0169276` | In-place edit of one recorded console line, `MAXWELL_LINUX_READY` to `POSITRON_LINUX_READY` |
| `local-agent-v0/{mission.json,verdict.json,server.log}` and `m2-exit/linux/verdict.json` | `c3f0f8a` and `83b2afe` | 2026-12-17 | Owner-approved privacy exception. Replaced eight home or checkout prefixes only. Original copies remain at `d1bf4fb`. See [local model](LOCAL-AGENT-v0.md#portable-paths-2026-12-17) and [Linux arguments](M2-exit.md#artifacts). |

Three consequences are worth knowing before citing these runs.

- The M0 and M1 numbers in the exit reports describe the last re-run. The
  header of each transcript names `a97a909`, while the files were published
  by `f85baef`.
- Commit `0169276` changed recorded observations by hand. The M0 transcript's
  UART event at sequence 8 and the verdict's `first_console` now read
  `hello from positron workload`. The machine emitted `hello from maxwell
  workload` on the recorded date. The Linux serial log's ready marker was
  edited the same way. To see what was recorded, read those three files at
  `0169276^`.
- 36 binary recordings still contain the old name, because their file names
  are hashes of their contents: `port.bin` and one workload image in each
  of `m2-exit/positron/`, `m2-service/`, `m3-society/` and the 15 run
  directories of `m4-shift-v1/`. They were correctly left alone.

**Rule from 2026-12-16.** A new run gets a new directory, named for the
experiment and the commit that produced it, for example
`m5-transition-f2c3665/`. An existing run directory is never written again.
A correction is added as a dated note in the report, as a new file, or as a
new run directory, and the index row gains the `superseded` or `rewritten`
status. Renaming the project, a key or a path is not a reason to edit a
recording.

The 20 December audit also found the following changes after that rule
landed in `1b73884`. The seven workspace and Wi-Fi paths and thirteen
Bluetooth paths below, together with the four redactions in `4455036`
listed above, account for all 24 modified raw paths through `de1bd9c`.
An addition to a JSON array changes an existing recording too. Use the
first publication or a specific revision when citing an older result.

| Artifact | First published | Replaced or edited in | Kind of change |
|---|---|---|---|
| `x86-ble/{kvm-0,kvm-16,tcg-0,tcg-16,manifest,warm}.json` | `fdbc25b` | `5f5ed3e`, `0ddf8b3` | Updated guest results and build manifest |
| `x86-ble/{kvm-ax211-rsa,kvm-ax211,tcg-ax211,readback-16,readback-ax211,unsupported}.json` | `5f5ed3e` | `0ddf8b3` | Updated guest and readback results |
| `x86-ble/console.png` | `5f5ed3e` | `3b7e782` | Replacement screenshot |
| `workspace/linux.json`, `workspace/chrome.json` | `d0ba2f5`, `d0f044a` respectively | `2e57dc6`, `23d99d5` | Revised results as services changed |
| `x86-touch/wifi-dma-kvm.json`, `x86-touch/wifi-dma-tcg.json` | `8a3014c` | `ce5fcb7`, `000c737` | Retirement trial and remapping revisions |
| `x86-touch/wifi-command-physical.json` | `19be618` | `b55fb41` | Added earlier control and interruption records |
| `x86-touch/wifi-direct-physical.json` | `55cec3a` | `2987f05` | Added a later trial |
| `x86-touch/wifi-boot-guests.json` | `66c6dc4` | `0e221e6`, `2b5808f`, `55cec3a`, `21410d8`, `2987f05`, `8e54947`, `cc973da`, `6201ada` | Successive guest results in one file |

Run `python3 -m tools.evidence_index --check-immutable HEAD` before a
commit, or replace `HEAD` with the previously published commit for a
branch check. The comparison needs a local Git ancestor and its history.
It checks intervening commits, the index and the working tree. A missing
ancestor, edited recording, removal or rename fails the check. Top-level
Markdown reports remain editable. A new path still needs review for a
distinct run directory, an appropriate index entry and faithful content.
The [first CI job](../RELIABILITY.md#before-the-emulator-tests) checks
the full history from `10fd0498` so a superseded push still counts.

## Ledgers

The plan's definition of done asks for an operator ledger consistent with
the transcript for every milestone. [`notes/`](../../notes/README.md#which-runs-have-a-ledger)
lists which milestones and experiments have one. In short: M0 to M3 have
ledgers in `notes/`, the 45 M4 runs keep theirs beside each transcript, and
M5, M6 and every later experiment have none.

## What is still open

The [external oversight experiment](../operator/OVERSIGHT.md) asks whether
a replaceable decision worker can recognize when its own diagnostics hurt
a service, correct the problem and verify the client outcome. That requires a
separate witness. The [plan](../../PLAN.md#external-operator-track)
keeps those checks in place as execution moves onto the supervised machine.
Physical boot and device confinement have their own
[board acceptance procedure](../../gate/targets/beaglev-fire.md).
