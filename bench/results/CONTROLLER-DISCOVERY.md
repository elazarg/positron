# Which controller differences matter to a driver?

**29 December 2026.** POSITRON had four observations to spend on an
unknown controller. With a strict deadline it sometimes left the fourth
unused. With one extra tick it asked whether a second packet would
erase the first. **Knowing the answer could save a read.** It chose
a working driver in all 128 combinations of controller and deadline
without ever narrowing the belief to one machine.

The [previous trial](REFLEX-LAB.md#keeping-a-late-report-pending)
assumed the controller would hold an unread packet. Here a new report
could replace it. We supplied 64 possibilities in advance and used
synthetic input in QEMU. A controller with an unmodeled response to a read
passed calibration and lost four packets. [That failure](#when-the-act-of-reading-changes-the-wire)
sets a limit on what we learned.

## A fourth question worth asking

After [building the gate and lab](../../workloads/reflex-lab/README.md#watch-the-operator-change-its-mind),
run `./positron bench reflex-lab --discover --pair --trace`. Compare
controllers 12 and 44. Both signal when a report becomes readable one
tick after its source. One keeps a queue. The other keeps only the
latest report. The RV64 resident starts with the same 64 hypotheses
on either attachment. It sees no controller number.

**Read immediately.** Inject samples at ticks 1 and 2, then observe
the wire at tick 3. It is high. On a fresh instance inject only at
tick 3. The wire is low. Try ticks 1, 2 and 3. The wire is high.
These three replies narrow the set from 64 to 32 to 16 to 8. All
eight remaining machines signal every new readable report, though
some can also signal during idle time. Service whenever the wire is
high. Storage no longer matters to this decision.

**Allow one tick.** The resident asks the same three wire questions
in a different order. Now it also injects tags 1 and 2 at ticks 0
and 1, waits through tick 3 and asks which tag comes out first.

| First tag | What remains possible | Service rule | Requests on eleven reports |
|---|---|---|---:|
| 1 | Four queues | On even ticks if either of the last two wire samples is high | 8 |
| 2 | Four single slots | Whenever the wire is high | 11 |

On the queue the first report becomes readable at tick 1. The reflex
waits until tick 2 and takes both together. On the single slot the
second report would already have overwritten the first. The deadline
determines whether learning about storage can save work.

## What the extra reasoning bought

The [task planner](../../workloads/reflex-lab/examples/discover/plan.rs)
looks ahead to the least costly driver it could use after each possible
reply. The identification strategy instead minimizes the expected
number of models left after the next observation. Both use the same
table solver and the same four-probe limit. A third strategy chooses
the best fixed set before seeing any replies. The oracle gets the true
model. It has the same driver language.

One unit of service cost is a request, including an empty request.
Each controller contributes 128 equally weighted situations, giving
8,192 opportunities per deadline. These costs exclude calibration,
CPU time and the price of sampling the wire. Probes break ties in
service cost. The last column counts controllers on which the rule is
safe and achieves the oracle's cost, even if the table differs.

| Deadline | Strategy | Probes across 64 | Mean models left | Requests | Matches oracle |
|---|---|---:|---:|---:|---:|
| Immediate | Task | 224 | 6.25 | 6,272 | 60 |
| | Identify | 256 | 3 | 7,488 | 30 |
| | Best fixed | 256 | 4 | 6,272 | 60 |
| | Oracle | 0 | 1 | 6,208 | 64 |
| One tick | Task | 256 | 3.25 | 4,840 | 58 |
| | Identify | 256 | 3 | 5,504 | 30 |
| | Best fixed | 256 | 3 | 4,868 | 52 |
| | Oracle | 0 | 1 | 4,808 | 64 |

With no observations, the cheapest universally safe rule polls every
tick under either deadline. Following the wire alone costs just 4,096
requests but is unsafe on 48 controllers for immediate delivery and
46 for delayed delivery.

**Choosing questions for the job mattered more than adapting them.**
The best fixed set tied the task planner on immediate service cost.
The planner saved one probe on 32 attachments. With slack, adapting
saved 28 requests over the best fixed set. On the specific eleven-packet
stream the two strategies tied under both deadlines.

## How much calibration is useful?

The [host sweep](reflex-lab/discover-cff16fec/host.csv) runs the same
Rust search against its own predictions. The [independent search](../reflex_lab/audit.py)
clocks a separate controller implementation and evaluates all 65,536
tables using sets of valid programs. It agrees at all five budgets.
The cells give requests and, in parentheses, total probes over all
64 attachments.

| Deadline | Budget | Task | Identify | Best fixed |
|---|---:|---:|---:|---:|
| Immediate | 0 | 8,192 (0) | 8,192 (0) | 8,192 (0) |
| | 1 | 8,192 (0) | 8,192 (64) | 8,192 (0) |
| | 2 | 7,168 (128) | 8,192 (128) | 7,168 (128) |
| | 3 | 6,400 (192) | 8,144 (192) | 6,832 (192) |
| | 4 | 6,272 (224) | 7,488 (256) | 6,272 (256) |
| One tick | 0 | 8,192 (0) | 8,192 (0) | 8,192 (0) |
| | 1 | 6,144 (64) | 6,144 (64) | 6,144 (64) |
| | 2 | 5,640 (80) | 6,144 (128) | 5,640 (128) |
| | 3 | 5,216 (192) | 6,096 (192) | 5,216 (192) |
| | 4 | 4,840 (256) | 5,504 (256) | 4,868 (256) |

With a budget of one and a strict deadline, even the best first
question buys nothing. With two observations the first question
becomes useful. Looking only at the immediate improvement would
miss that opportunity.

## What ran on the second hart

At budget four, the two adaptive strategies each visited 64 controllers
under both deadlines. All **256 continuous streams** delivered the
eleven packets once, in order, on time and byte for byte. The unmodified
host C driver produced the ten expected events and cancelled the final
multi-contact packet. Its event clock still uses the fixture's original
spacing. A separate check scores delivery against the synthetic clock.
The resident withheld the driver for a missing reply and for an
impossible wire value.

The resident emitted 32 distinct programs. We exercised all 16
input and history combinations on each program in the second cell
before using those transitions for replay. Including the two extra
devices there were 512 individual checks and 5,544 continuous calls
on hart 2. During each stream the driver received only a wire bit
and a clock phase. Its two history bits persisted in local RAM. The
host supplied the entire adapter and actually moved the bytes.

The table below uses the [recorded decisions and control replays](reflex-lab/discover-cff16fec/comparison.csv).
The continuous stream has 19 scored ticks per controller. The two
quiet ticks used to initialize history are counted separately. Only
the task and identification strategies ran that stream on RV64. All
short patterns are **host replays**, using measured transitions for
those two strategies. Each row covers 32,768 short streams, every
eight-bit pattern at both starting phases on each controller.

| Deadline | Strategy | Continuous requests | Warmup | Short stream requests | Failed short streams |
|---|---|---:|---:|---:|---:|
| Immediate | Task | 964 | 72 | 258,560 | 0 |
| | Identify | 1,104 | 120 | 334,208 | 0 |
| | Best fixed | 964 | 74 | 258,560 | 0 |
| | Always | 1,216 | 128 | 360,448 | 0 |
| | Wire alone | 608 | 64 | 180,224 | 22,608 |
| One tick | Task | 760 | 59 | 198,240 | 0 |
| | Identify | 824 | 88 | 246,784 | 0 |
| | Best fixed | 760 | 59 | 199,232 | 0 |
| | Always | 1,216 | 128 | 360,448 | 0 |
| | Wire alone | 608 | 64 | 180,224 | 18,236 |

## When the act of reading changes the wire

Both extra devices agree with an ordinary member of the family on
**all 32 possible probes**. More questions of the same kind cannot
expose either difference.

* **A two-packet queue** drops a third arrival while full. Both
  strategies passed both continuous streams and all short patterns.
  They serviced the queue often enough to avoid overflow. The trials
  tell us nothing about its true capacity.
* **A single slot** suppresses the next wire notification after a
  nonempty service. The first failing stream contains just two
  consecutive reports. At tick 1 the driver reads the first. At tick
  2 the second is ready but the wire is silent. The task planner's
  handler never reads it. During calibration a read always ends the
  experiment, so that causal effect is invisible.

| Muted slot | Continuous stream | Failed short streams out of 512 |
|---|---|---:|
| Immediate, task | Missed sources 1, 4, 10 and 15 | 402 |
| Immediate, identify | Three late | 402 |
| One tick, task | Missed sources 1, 4, 10 and 15 | 402 |
| One tick, identify | All eleven on time | 198 |

A missing report here means undelivered by the end of the stream.
It can still be sitting in the device. Only intact streams entered
the class driver. We kept these failures without changing the family
or retraining on them.

As a [follow-up diagnostic](../../tests/test_reflex_discovery.py),
we held the same two arrivals fixed and varied just the read at tick 1.
Without that read, both slots signalled at tick 2. With it, only the
ordinary slot signalled. Both actually contained the second report.
Neither planner had this experiment. In a [separate trial](READ-EFFECTS.md)
the resident could **act and observe again before resetting**. Physical
calibration, safe reset, noisy or changing devices, autonomous installation
and actual bus or interrupt cost remain open.

## How to reproduce it

The [protocol](../reflex_lab/DISCOVERY.md) was committed as `9b5394f9`
before scoring. The full run used a clean checkout of `cff16fec` with
Rust 1.97.1, Python 3.14.4 and QEMU 10.2.1. The [resident](../../workloads/reflex-lab/examples/discover/)
has 4,960 bytes of code and data in the loaded image. It replaces the
earlier timing experiment on hart 1. Hart 2 runs the 56-byte proposal
in a separate 64 KiB PMP cell. Both harts run in S-mode. The 44,976-byte
gate and the 6,048-byte original workload are unchanged.

Two fresh boots produced byte-identical `run.json` files. Each gate
log contained 7,346 calls and matching breakpoint traps. The 6,056
handler calls were separate from 266 planner entries and 1,024
resumptions, including the two refusal checks. Both boots changed
stack bytes as far as 16,080 bytes below the top of the planner cell.
That is a lower bound on stack use. Elapsed time and periodic tick
events can vary. The repeated boot checks reproducibility on the same
inputs. It adds no new controllers.

Follow the [build guide](../../workloads/reflex-lab/README.md#watch-the-operator-change-its-mind).
From a checkout containing this report, run

```sh
data=bench/results/reflex-lab/discover-cff16fec
out=$(mktemp -d)
python3 -m bench.reflex_lab.score "$data/run.json" > "$out/comparison.csv"
cmp "$out/comparison.csv" "$data/comparison.csv"
cargo run --locked --release --manifest-path workloads/reflex-lab/Cargo.toml \
  --example discover > "$out/host.csv"
cmp "$out/host.csv" "$data/host.csv"
./positron build gate reflex-lab
./positron bench reflex-lab --discover --trace --out "$out/guest" \
  --check "$data/run.json"
python3 -m unittest tests.test_reflex_discovery
```

The [offline check](../reflex_lab/score.py) replays the recorded
transitions, reconstructs the expected packets and events and compares
every selection with the host search. The full command also compiles
the C driver, runs both harts, checks the cell boundaries and code
readbacks, validates the gate transcript and compares the new run.
It never loads instructions from a recording. The raw gate log and its
binary payloads stay in the output directory.

In [run.json](reflex-lab/discover-cff16fec/run.json) each probe records
the question number, observed value and mask of hypotheses **before**
the reply. `live` is the final mask. Read these as 64-bit integers.
`selection.services` is a joint cost over the surviving group. Counting
it once per attachment would overcount. The comparison instead costs
each table on the actual controller. The `native` strings start at tick
−2. Each delivered pair names a source tick and its service tick.
`replay` counts all 512 short streams and keeps the first failure. The
`audit` section includes the fixed questions and both simple drivers.
