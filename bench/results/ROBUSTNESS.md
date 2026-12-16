# How much can we trust a running POSITRON machine?

Review of `b543215`, 15 December 2026. The measurements use QEMU 10.2.1
on one host. This review added probes and recordings and left runtime
behavior unchanged.

**I would trust the gate to supervise the tested handoffs in a lab. I
would supervise the operator.** The distinction matters when a machine
makes a promise to a user. It can restore an earlier processor context
and still owe the user a file, a reply or a working program.

| Question | Assessment | Deciding evidence |
|---|---|---|
| Can the machine take control back? | Strong within the tested RV64 configuration | A forced timeout restored predecessor progress 300 times. The formal model states its hardware assumptions. |
| Can a running service change implementation? | Convincing for explicit interfaces | Ten complete comparisons, each with a client checking the bytes and decisions. |
| Will service stay responsive? | Variable | A request on a fixed path took over a second. A previous run disconnected. |
| Can an operator safely retry after silence? | Depends on the command surface | One interactive channel can still execute a request after reporting a timeout as a refusal. |
| Does a successful replay establish the same history? | Insufficient by itself | Missing commands and different trap fields can survive strict replay. |
| Will an improvised world keep its promises? | Limited to behaviors someone has specified how to observe | The DOS repair had a revision, a dedicated checker and a prepared fix. |

## Architecture and design

The strongest architectural choice is **separating the ability to regain
control from the intelligence choosing what to run**. A faulty successor
cannot grant itself the descriptor's I/O through the normal transition
protocol. The [gate](../../gate/src/transition.rs) withholds that grant
during the provisional phase and checks generation, deadline, hart and
memory layout at local acknowledgement. After acknowledgement the
predecessor can no longer be restored by that timeout. A later semantic
mistake requires another action, possibly a correction visible to the user.

The [Lean models](../../formal/README.md) build successfully. They cover
authority, increasing commit sequences, provisional exclusion, timer
opportunities and selected controller properties. They model the protocol.
There is no checked correspondence from these definitions to every Rust
instruction, device operation or Python callback. The timer result assumes
physical time advances and interrupts arrive. Actual commit sequencing
depends on the code that owns each effect. The [control trial](CONTROL-v0.md)
tested this with a RAM journal. The [NIC trial](M5-progress.md) required
device-specific quiescence. A CPU memory grant alone cannot constrain DMA.
[Physical acceptance](M6-progress.md) remains open.

The implementation has several distinct ways of changing behavior.
[Unix](../../harness/worlds/unix/control.py) holds a specific call and can
discard a faulty provider before publishing the reply. [DOS](../../harness/worlds/dos/synthesis.py)
checks a generated decision against an interpreter and the allowed actions.
The [interactive operator](../../harness/worlds/mind.py) can issue a sequence
of load, configure and start commands. Those commands have no collective
commit point. A successful test of one mechanism says little about an
interruption in the middle of another. This is the main cost of putting
policy outside a small gate.

For the intended AI, the hardest design problem is **who can tell that the
user's goal still holds after a change**. In the [DOS repair](DOS-IMPROVISATION.md)
the checker recognized a particular board and a sentry that failed to
fall. That failure remained visible through later launches. An unfamiliar
program lacks that observer. In the [blind terminal trial](OPTIMISTIC-v0.md),
a clean exit and a valid transcript coexisted with long holds and misleading
system counters. A watchdog can detect loss of progress and miss both kinds
of mistake. An independent consumer checking the result, as below, makes a
much stronger test.

## New live measurements

The [transition verdict and raw samples](robustness/transition.json)
cover 400 increasing generations on one four-hart machine with 64 KiB
cells, a 100 ms watchdog and a 5 ms rollback deadline. All six benchmark
checks passed. These are machine-clock gaps in a RAM-only probe. Host
staging and device draining are outside the interval. The artifact paths
in the verdict refer to the original run directory. Only the verdict
with raw timing samples is archived for this repeat.

| Interval | Samples | Median | p99 | Maximum |
|---|---:|---:|---:|---:|
| Successful handoff | 100 | 1.170 ms | 1.636 ms | 2.615 ms |
| Forced rollback including deadline | 300 | 6.331 ms | 6.801 ms | 8.377 ms |

> **What this table supports (label added 2026-12-16).** Only
> [`robustness/transition.json`](robustness/transition.json) is archived for
> this run. The transcript it names
> (`build/review-b543215/transition/transcript.jsonl`), the port log, the QEMU
> log and the gate and probe images are not in the repository. The run cannot
> be replayed, the recorded gate hash cannot be matched to a stored image, and
> the six passing checks are the runner's own summary. The "restored
> predecessor progress 300 times" row in the opening table rests on this one
> file from one machine. Recomputed from its tick arrays: both sample counts
> and all six timings match (11,703 / 16,357 / 26,148 and 63,308 / 68,013 /
> 83,771 ticks of 100 ns) and there are 400 generations.

Ten fresh boots each ran the [same changing workload](SYNTHESIS.md) on
one connection across 21 strategies, 576 calls each. All **120,960 replies**
passed, of which **5,760** used the joint optimizer. Each joint pass
installed two implementations. The joint pass beat the separate service on
mean time in all ten runs. A fixed plan with advance knowledge won each time.
The seeds vary the ordering and thresholds within a designed conflict
pattern. These are repeated trials of one workload family.

| Seed and client journal | Joint mean µs | Separate mean µs | Longest joint gap ms |
|---|---:|---:|---:|
| [3](robustness/3/client.jsonl) | 39.93 | 58.10 | 2.516 |
| [7](robustness/7/client.jsonl) | 38.73 | 58.62 | 2.773 |
| [13](robustness/13/client.jsonl) | 39.00 | 58.88 | 2.513 |
| [17](robustness/17/client.jsonl) | 38.50 | 58.48 | 2.037 |
| [29](robustness/29/client.jsonl) | 35.28 | 57.00 | 1.734 |
| [37](robustness/37/client.jsonl) | 37.64 | 59.30 | 2.486 |
| [137](robustness/137/client.jsonl) | 36.99 | 58.23 | 1.600 |
| [269](robustness/269/client.jsonl) | 39.08 | 55.66 | 2.277 |
| [419](robustness/419/client.jsonl) | 36.26 | 56.88 | 1.700 |
| [997](robustness/997/client.jsonl) | 35.86 | 61.21 | 1.893 |

Ticket 6,934 of [seed 137](robustness/137/client.jsonl#L217) took
1,002,070,701 ns during the [fixed direct/fresh pass](robustness/137/transcript.jsonl#L146).
It was the 22nd call of that pass. The connection survived. The log does
not localize the delay to the host, guest, storage or scheduling. The
100 ms decision budget in the [workshop](../../harness/worlds/unix/workshop.py)
covers a narrower interval than the client measures. An [earlier interrupted
attempt](SYNTHESIS.md#joint-pass) in a different fixed pass remains unresolved.
The evidence does not establish a shared cause or an end-to-end latency bound.

## Reproduced failure modes

These findings apply to the reviewed revision. The [follow-up and
regression checks](CONTINUITY.md#regression-checks-from-the-review) record
the subsequent fixes. Running the probes now exercises the current code.

These [probes](../robustness.py) use the real operator queue, writer,
validator and replay code with a deterministic test machine. See the
[recorded output](robustness/probes.json). They exercise ordinary delays,
record loss and resumption in temporary files.

1. **Timeout and refusal are ambiguous.** With the display loop delayed,
   `MindPort.submit("configure example")` raised `MindRefused`. No dispatch
   had begun. The next [service turn](../../harness/worlds/mind.py#L67)
   performed the configuration, changing byte 00 to 01. A caller that
   treats refusal as a definite failure can now retry or move on incorrectly.
   This applies to the interactive mind channel. The Unix and DOS request
   protocols have their own deadline checks.
2. **A missing write can produce a successful replay.** Remove the first
   of two independent writes, preserving the original numbers. Both
   [validation](../../harness/transcript/replay.py#L525) and strict replay
   succeed. The first location remains 00 instead of 61. Validation checks
   increasing sequence numbers while the writer promises consecutive ones.
   Replacing the line with unreadable JSON produces a validation error,
   yet strict replay still succeeds because it uses a tolerant iterator.
   The [live CLI path](../../harness/cli.py#L162) calls replay directly.
   Forgiving an incomplete final line is useful. Losing an interior command
   changes the experiment.
3. **Event identity is weak.** A recorded trap on hart 1 with cause 2
   matched a trap on hart 2 with cause 3. The [event waiter](../../harness/transcript/replay.py#L320)
   checks the name. It permits timing variation, but also loses distinctions
   that would matter when attributing a repair to a specific fault.
4. **Resumption can reuse a sequence.** A valid final note containing
   65,536 characters pushes its beginning past the [writer's tail scan](../../harness/transcript/writer.py#L206).
   Closing and reopening the file produced 0, 1, 0. The validator caught
   the duplicate. No crash was needed.

I also checked all 100 tracked `bench/results/**/transcript.jsonl` files at
the reviewed revision. All 20,069 records had consecutive sequence numbers
starting at zero in each file, and validation reported zero problems.
This is a structural check. Even perfect numbering cannot reveal an
entire missing suffix without an independent end marker. The synthesis
verifier requires such a marker and checks the client journal separately.

## What would change this assessment?

* **Command outcome.** Delay dispatch, execution and acknowledgement
  separately. A request that expires before dispatch should have no effect.
  For an operation already in flight, a caller needs an identifiable outcome
  it can reconcile before retrying.
* **Evidence.** Detect gaps and corrupt interior records before replaying
  changes. Compare stable event fields and name any permitted variation.
  Reopen clean and interrupted histories with arbitrarily long final records.
* **Continuity.** Measure the time between useful outputs as seen by the
  client during an operator stall, a failed replacement and a return to
  service. Require a domain-specific check for every promise the next
  implementation inherits. For the terminal, that might be opening the
  same edited file from a second process after changing providers.

## Reproduce

Run from a built checkout using fresh work directories. The first block
checks the probes and all ten archived comparisons without starting QEMU.

```sh
python3 -m bench.robustness
for seed in 3 7 13 17 29 37 137 269 419 997; do
  ./positron bench synthesize --verify "bench/results/robustness/$seed"
done
```

For fresh measurements use the [build prerequisites](../../README.md#running)
and the pinned Lean toolchain.

```sh
(cd formal && lake build)
./positron kloc --stage stage2
./positron build gate transition-probe dos-drive user-relay
./positron bench transition --workdir run/review/transition --successes 100 --rollbacks 300
for seed in 3 7 13 17 29 37 137 269 419 997; do
  ./positron bench synthesize --compare --workdir "run/review/$seed" --seed "$seed"
done
```

The focused regression run passed 201 tests. The [CI workflow](../../.github/workflows/ci.yml)
runs the emulator-free suite, Lean, reproducible builds and selected live
tests. The following selection includes additional live tests. Build
the [Unix](../../worlds/unix/README.md) and [DOS](../../worlds/dos/README.md)
prerequisites first. Check for skipped tests when comparing results.

```sh
python3 -m unittest -v tests.test_gate_boot tests.test_control_loop tests.test_transition \
  tests.test_net_become tests.test_unix_world tests.test_dos_live tests.test_synthesis \
  tests.test_mind tests.test_transcript
```
