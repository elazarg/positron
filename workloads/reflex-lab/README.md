# Rehearse an input reflex on a model built from observations

A report interrupt arrives. How long should the handler wait before its
one read? What if the controller wakes more slowly after a pause? The
[resident](src/main.rs) asks for observations, builds an executable
approximation of the adapter, emits RV64I instructions and runs them
against that model. A separate processor then tries the selected words
against the [external fixture](../../bench/reflex_lab/device.py).

The simulator, learner and code generator occupy one optional S-mode
workload. The gate has no firmware model. The experiment uses synthetic
time and input. It never opens a laptop's bus, asks firmware for ownership
or installs a driver on a physical device.

## Watch the operator change its mind

Use the [RV64 build tools](../../README.md#running), a host C compiler
and QEMU RISC-V on Linux. From the repository root, with the pinned Rust
toolchain and LLVM tools installed, run

```sh
export PATH="$(rustc --print sysroot)/lib/rustlib/x86_64-unknown-linux-gnu/bin:$PATH"
./positron build gate reflex-lab
./positron bench reflex-lab --profile drift --trace
```

Look for a proposed one-tick wait after five idle ticks. During the
independent check the device is still busy. The resident discards that
model, measures again and asks for four ticks. The second processor
tries the revised handler. Ten accepted packets should reach the
unmodified [class driver](../../gate/x86/i2c_pad/pad.c) in the host
test and produce two strokes, a tap and a button press and release.

Compare three tests with the same starting observations.

```sh
./positron bench reflex-lab --profile spot --trace
./positron bench reflex-lab --profile boundaries --trace
./positron bench reflex-lab --profile notch --trace
```

* **spot** checks only the next idle interval. The model misses a
  slowdown at longer intervals. An independent guard blocks the third read.
* **boundaries** checks both ends of each learned interval of constant
  delay as well. It detects the same slowdown and recalibrates.
* **notch** changes the delay only inside an interval. The stronger
  check misses it. A blocked read is an expected negative result.

## Compare proposals after one calibration

Keep the observations fixed and vary the code, its delay table and the
faults injected by the simulator.

```sh
./positron bench reflex-lab --screen --trace
```

The bench builds a small [RV64 checker](examples/screen.rs) and loads
it over the learner after one **sleep** trial. In the output, `bit-id`
is a handler that checks only the lowest bit of the report ID. It
rejects the learner's usual bad reply but accepts a different wrong ID.
The `pair` handler passes every single-bit check. Two fields must change
together to reveal its mistake.

The [comparison](../../bench/results/REFLEX-LAB.md#which-mistakes-did-rehearsal-catch)
gives every proposal a turn in the second cell, including the rejected
ones. The inputs there are synthetic. Actions stay in RAM. To try your
own words in the interpreter alone, pass them to `pad::check` with the
learned table and model. Use `pad::check_cases` to change the corruption
mask or damage two fields at once. The native comparison uses only the
fixed, terminating variants in [screen.py](../../bench/reflex_lab/screen.py).

## Recover the third report

Run the missed change first, then allow the operator to revise its plan
while the report is pending.

```sh
./positron bench reflex-lab --profile notch --trace
./positron bench reflex-lab --pending --trace
```

The second command takes about two minutes on the test host. Look for
**wake 7**. The first two reports have already reached the driver.
Tick 3 passes and the controller is busy. If the report has to be read
as soon as it becomes available, the next checks are at ticks 4, 5, 6
and 7. If one tick of lateness is acceptable, checks at 5 and 7 suffice.
**Wake 8** falls outside the window. Both plans expire at tick 7.

The [resident checker](examples/pending.rs) replaces the learner in the
same cell. It tries the original edge instructions with another 16-byte
table, starting from a proposal to give up whenever the device is busy.
At every proposed poll it forks into ready and still busy. A poll that
skips too many ticks can miss the earliest possible wake. An early stop
can lose the report. A counterexample revises one entry and starts the
check again from the observed busy tick.

During this continuation the harness points `a1` at `0x81b01010` and
uses the low three bits of register byte 0 for the current tick and bit
3 for readiness. Outputs 0–7 name an absolute next tick, 8 requests the
one read and 9 stops. The guard rejects a read while busy and a timer
that cannot advance. The original delay table and completion path stay
in place. This assumes a separate status query and a report that waits
for the reader. Time spent in the operator costs no device ticks here.

The [comparison](../../bench/results/REFLEX-LAB.md#keeping-a-late-report-pending)
also runs every single-entry edit of the second plan from tick 3. One
admitted edit asks for a premature read when started at tick 4 instead.

## Which machine differences matter?

Start with two anonymous controllers. Both signal when a report becomes
readable. One keeps a queue. The other keeps only the latest report.
The resident starts each trial with all 64 possibilities from the
[protocol](../../bench/reflex_lab/DISCOVERY.md).

```sh
./positron bench reflex-lab --discover --pair --trace
```

Read the lines after **RV64 trials**. Each observation comes from a new
four-tick experiment chosen by the resident. A wire observation costs
one probe, as does a read of the first available tag. The number at
the left counts the machines still possible **before** each question.
Compare the two attachments at the same deadline, then change only
the deadline. With one tick of slack the queue takes eleven reports
in eight requests. The slot needs eleven. The [full results](../../bench/results/CONTROLLER-DISCOVERY.md)
include an extra device that passed the same calibration and lost four
packets.

The full run omits `--pair`. It takes several minutes because the harness
stops a hart at every observation and every service decision. The first
table in either command is a host computation over the whole family.
To run the resident's search on the host alone, with replies from its
own models, use the second command below.

```sh
./positron bench reflex-lab --discover --trace
cargo run --locked --release --manifest-path workloads/reflex-lab/Cargo.toml \
  --example discover
```

The [resident](examples/discover/main.rs) replaces the first workload
in hart 1's cell. Its 64-bit belief starts with every bit set. Bit
`32 * latest + 16 * (lag - 1) + wire` describes one [model](examples/discover/model.rs).
The low four bits encode the notification truth table indexed by
`source + 2 * newly_readable`. The [planner](examples/discover/plan.rs)
branches on replies. Each leaf needs one table covering all remaining
machines. It may stop early. At the breakpoint only the actual reply
comes back from the [device](../../bench/reflex_lab/controllers.py).
A zero is a valid observation. A missing or impossible reply ends the
attachment without a candidate.

For each possible new report, simulate waiting one tick. Would the
same report still be there and on time? If so, service on this input
**or** the next one suffices. Otherwise service now. These requirements
form a graph on 16 inputs. The model gives each input a weight equal
to its frequency over the test windows. A minimum weight vertex cover
chooses the least costly set of inputs on which to request service.
The independent [host check](../../bench/reflex_lab/audit.py) instead
clocks the device and tracks the validity of all 65,536 tables in parallel.

The [emitted handler](examples/discover/reflex.rs) is 14 instructions.
It receives a raw wire bit at `a0[0]`, its two saved bits at `a1[0]` and
the clock phase in `a2`. Table bit `8 * phase + 2 * history + wire`
selects service. It updates its history and writes a zero or one to
`a0[40]`. Hart 1 interprets all 16 transitions. The harness checks the
instruction template and reads back the exact 56 bytes in hart 2's
cell before executing there. The adapter drains packets and feeds the
host class driver. The RV64 program decides **when** to ask for service.
Neither hart sees the scoring tags or the true model number.

## Can a read change the next notification?

Two single-slot controllers give the same answers to every experiment
above. One goes quiet for a tick after a read returns data. Give the
resident a chance to **read and then listen** before the adapter resets.

```sh
./positron bench reflex-lab --effects --pair --trace
```

Look at slots 106 and 74 under the immediate deadline. In the last
probe the resident injects at ticks 0 and 2. At tick 2 the adapter
reads and discards the first report. When the second becomes readable
at tick 3 the ordinary slot signals and the muted one stays low.
The resident still has sixteen plausible controllers for each slot.
It can already choose a different driver for each.

Look for the line beginning **Inject at**. For the muted slot the
resident predicts what would happen with the same two injections if
it skipped that read. After the proposal is frozen the harness tests
both versions on fresh devices. The resident never sees those answers.
A zero in the pairs column means no attachment in that row produced
a unanimous prediction of a change.

The [protocol](../../bench/reflex_lab/EFFECTS.md) varies two things.
`intervene` permits a read before the final observation during
calibration. `feedback` lets the handler see whether its previous
request returned data during service. A zero hides the result while
leaving the actual controller response alone. `slack` is the allowed
delay in ticks from readability. Each attachment gets at most four
observations. A missing or impossible answer withholds the driver.

The [planner](examples/effects/plan.rs) starts with seven unknown
bits. Six describe how the wire depends on the previous request and a
new arrival. One selects queue or slot. The resident predicts all 64
experiments on all 128 models. It checks that each informative question
reveals just one bit. This allows a two-byte belief, the `known` mask
and the corresponding `value`. It finds the cheapest safe driver for
each of the 2,187 possible partial assignments once per deadline and
feedback setting, keeping one packed cost and table per assignment.
Only the answers to the chosen experiments narrow the live belief.

The [handler](examples/effects/handler.rs) reads the wire at `a0[0]`,
the completion bit at `a0[1]`, its own last request at `a1[0]` and
clock phase in `a2`. The handler uses table bit
`6 * phase + 2 * (last_request + completion) + wire` to decide whether
to read. It saves this decision and writes it to `a0[40]`. Hart 1
interprets the 16 instructions for every possible input and checks
the resulting transitions against the survivors.
Hart 2 runs the same 64 bytes on a separate synthetic controller.

Each table induces its own [state graph](examples/effects/machine.rs).
Start empty in either clock phase. From each reachable state try both
a new arrival and a quiet tick. The decision determines both buffer
contents and the next wire response. The controller can be idle,
have one waiting report, or have just answered an empty or nonempty
read. These four states per phase suffice until a failure. A repeated
state adds no new obligation. A lost or overdue report rejects the
table. This covers arbitrarily long streams **within the supplied
family**.

### Generate the candidates

The [planner](examples/effects/plan.rs) can search far fewer tables
than the 4,096 possible 12-bit patterns. Give it two bits per outcome
of the last tick. Each pair selects service on a low wire, a high
wire, both or neither. Repeat the six bits in both clock phases.
Skip patterns that never service after a skip, since the device can
start in that state. When completion is hidden the high pair stays
zero. With one tick of slack, also allow just the low pair in phase
zero and no service in phase one. This gives a queue a chance to
batch reads. The resident still emits and checks all 64 bytes.

Run the [comparison](../../bench/reflex_lab/EFFECTS.md#follow-up-after-examining-the-winners)
from the repository root. A mismatch in either cost or the selected
table stops the run. The last two columns count changes and higher
costs if we leave out the three rules that serve in just one phase.

```sh
cargo run --release --locked --manifest-path workloads/reflex-lab/Cargo.toml \
  --example effects -- --candidates
python3 -m unittest tests.test_reflex_effects
```

For the [startup comparison](../../bench/reflex_lab/startup.py), build
the gate and lab as above. Use a local build of the old planner.
The runner checks its bytes against the original recording.

```sh
old=$(mktemp -d)
git worktree add --detach "$old/original" dfb3f863
(cd "$old/original/workloads/reflex-lab" && cargo build --release --locked --example effects)
python3 -m bench.reflex_lab.startup \
  "$old/original/build/cargo/riscv64imac-unknown-none-elf/release/examples/effects" >"$old/boots.json"
git worktree remove "$old/original"
```

Use the separate short streams for cost. Each table pays for requests
on every eight-tick source pattern at both starting phases, including
the two priming calls and all trailing calls. The [host check](../../bench/reflex_lab/effect_audit.py)
works backwards from failure and simulates the short streams in parallel.
It compares all 4,096 tables. The full bench also tries two controllers
with longer memories. The [full results](../../bench/results/READ-EFFECTS.md)
include the failures. To inspect the host search alone, use the last
command with a model number, or omit `-- 74` for all budgets.

```sh
out=$(mktemp -d)
./positron bench reflex-lab --effects --trace --out "$out/guest"
python3 -m bench.reflex_lab.effect_score "$out/guest/run.json"
cargo run --locked --release --manifest-path workloads/reflex-lab/Cargo.toml \
  --example effects -- 74
```

## When does a driver need a longer history?

Try the two devices that defeated the previous controller model.

```sh
./positron bench reflex-lab --memory --pair --trace
```

Start at **streak, Revise at 9**. The earlier three questions
suggested reading on a high wire. Look for questions 37 and 103. Both
end with a packet ready at tick 3 and a successful read at tick 2.
Question 103 also arranged a successful read at tick 1. The wire
changes from high to low. The resident reports the first question
where the proposed instructions would have skipped a ready packet.

It can fix this without adding a register. Read on either signal after
receiving data. Keep following a high wire after a skipped or empty
read. The resident emits table `0xeba` in the [same 16 instructions](examples/effects/handler.rs).
The host replays the earlier proposal. Only the newly checked handler
is eligible to run on hart 2.

The [protocol](../../bench/reflex_lab/MEMORY.md) fixes an immediate
deadline. Each tick has three possible service outcomes, skip, empty
and data. The [slot](../../bench/reflex_lab/memory_model.py) remembers
two of them. A wire response to a new arrival thus has nine entries.
There are 512 possible arrival maps. Each also has 512 possible maps
for quiet ticks. Probes always end on an arrival. The counts printed
in the trace refer only to the arrival maps.

The handler sees just the latest outcome. For each possible latest
outcome the [planner](examples/memory/plan.rs) checks whether the
three arrival predictions agree across all older outcomes. One
unmeasured bit is enough to leave both signals possible. A disagreement
also forces a read on both signals. On agreement the handler can skip
on the opposite signal. This is a local requirement for **every**
history, even one the handler might never reach from empty.

**Plan at 4** lets the resident choose its initial experiments under
that requirement. **Revise at 9** spends its first three observations
on the previous proposal, then chooses further tests. Both numbers
are upper limits. A pair of conflicting replies can make the third
test of that group unnecessary. The resident calculates which question
to ask by minimizing expected requests, then observations and
calibration reads. It runs the instructions in its interpreter and
checks coverage again before handing over the final program.

For each last outcome, the search needs the number of replies in
agreement so far (zero to three) or the fact that they disagree. This
gives 125 cases for planning. The actual replies stay in the belief
and set the polarity of the emitted rule. Compare [the host search](../../bench/reflex_lab/memory_audit.py),
which keeps explicit sets of arrival maps. Run the Rust planner alone
with a model number, or omit `-- 255` to print all budgets.

```sh
cargo run --locked --release --manifest-path workloads/reflex-lab/Cargo.toml \
  --example memory -- 255
out=$(mktemp -d)
./positron bench reflex-lab --memory --trace --out "$out/guest"
python3 -m bench.reflex_lab.memory_score "$out/guest/run.json"
```

The full guest run covers all arrival maps on a slot with a low idle
wire, plus one longer history. The planner never learns that idle
behavior. Its costs average over all quiet maps. A device that
remembers three data reads can still fool every available probe.
The [measurements](../../bench/results/CONTROLLER-MEMORY.md) include
the first lost report and the costs across both sets of devices.

## Read a workspace revision

The [readback example](examples/readback/main.rs) uses this simulator
and the existing two-cell gate setup with a Linux filesystem adapter.
Test the search and instruction checks on the host, or run the
[editor trial](../../bench/readback/README.md) to exercise both guests.
With [`--require-storage-read`](../../bench/portable_keep/README.md#require-a-storage-read)
a real request doubles as a probe. For each permitted span, the
resident predicts the possible sets of surviving models for rejection,
an uncharged read and a charged read. The host checks those predictions
and supplies the live result.

```sh
cargo test --locked --manifest-path workloads/reflex-lab/Cargo.toml --example readback
```

On the host, [export the decisions](../../bench/control_language/README.md#hand-a-read-to-another-worker)
with `--decisions` to compare the next read, the full sequence after
rejections and the replies a worker should expect. They can require
different information about the same set of candidate machines.

## Repeat the measurements

```sh
data=bench/results/reflex-lab/v1
out=$(mktemp -d)
./positron bench reflex-lab --out "$out/guest" --check "$data/run.json"
./positron bench reflex-lab --screen --out "$out/screen" \
  --check bench/results/reflex-lab/screen-v1/run.json
./positron bench reflex-lab --pending --out "$out/pending" \
  --check bench/results/reflex-lab/pending-v1/run.json
discovery=bench/results/reflex-lab/discover-cff16fec
python3 -m bench.reflex_lab.score "$discovery/run.json" > "$out/comparison.csv"
cmp "$out/comparison.csv" "$discovery/comparison.csv"
./positron bench reflex-lab --discover --out "$out/discovery" \
  --check "$discovery/run.json"
effects=bench/results/reflex-lab/effects-9432cafd
python3 -m bench.reflex_lab.effect_score "$effects/run.json" > "$out/effects.csv"
cmp "$out/effects.csv" "$effects/comparison.csv"
./positron bench reflex-lab --effects --out "$out/effects" \
  --check bench/results/reflex-lab/effects-5145e15b/run.json
python3 -m bench.reflex_lab.effect_score "$out/effects/run.json" | cmp - "$effects/comparison.csv"
memory=bench/results/reflex-lab/memory-03716ae3
python3 -m bench.reflex_lab.memory_score "$memory/run.json" > "$out/memory.csv"
cmp "$out/memory.csv" "$memory/comparison.csv"
./positron bench reflex-lab --memory --out "$out/memory" \
  --check "$memory/run.json"
cargo test --locked --manifest-path workloads/reflex-lab/Cargo.toml \
  --lib --example pending --example discover --example effects --example memory
python3 -m unittest tests.test_reflex_lab tests.test_reflex_discovery \
  tests.test_reflex_effects tests.test_reflex_memory tests.test_i2c_pad
cargo run --release --manifest-path workloads/reflex-lab/Cargo.toml \
  --example sweep > "$out/sweep.csv"
cmp "$out/sweep.csv" "$data/sweep.csv"
cargo run --release --manifest-path workloads/reflex-lab/Cargo.toml \
  --example sweep -- --timing > "$out/timing.csv"
```

The runner creates a fresh output directory. It validates the full
gate transcript and saves a compact summary. Without `--out` these
files are temporary. `--check` compares fresh decisions, probe order,
code hashes, counts, readbacks and events. Elapsed time and the deepest
changed stack byte are observations that can vary. The archive supplies
no executable code. See [measurements and limits](../../bench/results/REFLEX-LAB.md).

## What the simulated firmware knows

[Learning](src/learn.rs) starts with 16 possible idle intervals. For
each interval the first ready tick is somewhere in 0–7 or outside the
window. Each probe gets one readiness bit from a fresh synthetic
interrupt. Within a trial, readiness stays high once reached. The
resident checks the proposed tick and, if positive, the tick just
before it. It refuses the whole profile if any interval is too slow.

* **Predict** tries the preceding interval's delay, starting at zero.
  If the boundary moved, it bisects the remaining range.
* **Split** tentatively assumes longer idle never shortens the wait.
  It chooses the query that eliminates the most unresolved pairs in
  the worse of the two outcomes. It challenges inferred boundaries by
  direct observation. A contradiction drops the ordering assumption,
  keeps the measured bounds and bisects the remaining ranges.

For each successful calibration the resident requests one reply prefix.
The [model](src/pad.rs) uses status, actual byte count, two length bytes
and report ID. It assumes one report format, checks a consistent size
of 3–64 bytes and requires a nonzero ID. One observation cannot establish
that the device always uses this format.

At an interrupt the model queues readiness. The candidate queues its
timer. Earlier insertions win ties. A read must be on the first ready
tick. At that boundary the operator forks the pending completion into a
normal reply and five replies, each with one damaged byte. The initial
proposal waits zero ticks and accepts everything. A timing counterexample
changes the delay from that interval onward. A bad acceptance adds a
comparison against the sampled byte. Each change starts the checks
again. The search allows 16 timing changes and five comparisons. The
frame contract and repair operations are supplied in advance.

## Execution and authority

The [simulator](src/sim.rs) uses the hosted gate's [integer instruction
decoder](src/rv64.rs). A fork copies a peripheral,
pending events, RAM and a reference to immutable code. Registers live
only during a callback. The clock jumps between events. A callback is
atomic in logical time and may execute at most 32 instructions here.
An illegal operation, missing effect or exhausted budget stops the
search. No interpreter access falls through to the surrounding machine.

The original timing experiment uses this interface. The controller
experiments above reuse the addresses with their own smaller contracts.

| Location | Meaning |
|---|---|
| Hart 1, `0x81a00000` | Resident operator, code and stack in a 64 KiB PMP cell. Breakpoints request samples, capture, review and finish. |
| Hart 2, `0x81b00000` | Separate 64 KiB PMP cell. The exact 108 tested code bytes enter here in both the simulation and native trial. |
| `a1 = 0x81b01000` | 16 delay bytes indexed by idle interval. |
| `a0 = 0x81b02000` | Offset 0 holds the idle interval. Offsets 1–5 expose the completion prefix. A single byte at offset 40 requests a delay, forwarding (8) or cancellation (9). |
| `a2` | Zero for the interrupt, one for completion. Each callback ends at EBREAK. |

The [harness](../../bench/reflex_lab/guest.py) mediates the second
cell's ordinary RAM and checks the code and table by readback.
It supplies no physical device address. A review sends back bits
for readiness at and just before each proposed time. The resident
allows one fresh calibration. The harness erases and reads back the
trial buffers after use. A failed check does not undo an earlier effect.

To try another peripheral, implement `sim::Device` with private state,
supply the modeled register accesses and schedule events in `sim::Clock`.
Place the proposed words in a `sim::Machine` and copy it before varying
the next event. The [tests](src/tests.rs) show a second register model,
an infinite loop, invalid accesses, duplicate effects and divergent forks.
Only the proposed RV64I instructions are interpreted. Device models and
checkers are trusted Rust code within the disposable workload.
