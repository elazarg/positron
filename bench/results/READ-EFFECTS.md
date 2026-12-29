# When reading a report silences the next one

**29 December 2026.** The [previous driver](CONTROLLER-DISCOVERY.md#when-the-act-of-reading-changes-the-wire)
lost four of eleven packets on a single-slot device. This time
POSITRON took all eleven on time. It predicted that reading one
report would silence the notification for the next, then generated
a 64-byte RV64 handler that knew when to read on a quiet wire.

**How much did it need to learn?** Allowing for silence in the model
already made a cautious driver possible. It took 18 requests on this
stream. Trying a read during calibration and giving the handler one
bit of feedback cut that to 17 on the muted slot and 11 on an ordinary
one. On two other devices the same optimization [hid losses](#could-the-driver-see-the-loss).
All observations here come from synthetic controllers in QEMU or host
replays.

## What the resident actually asked

Run the [two-slot demo](../../workloads/reflex-lab/README.md#can-a-read-change-the-next-notification).
The operator starts with 128 possible controllers and an immediate
deadline. An injected packet becomes readable one tick later. Every
probe uses a fresh device. The only reply here is the wire at tick 3.

| Possible before reply | Inject at ticks | At tick 2 | Ordinary (106) | Muted (74) |
|---:|---|---|---:|---:|
| 128 | 2 | Skip | 1 | 1 |
| 64 | 2 | Read an empty device | 1 | 1 |
| 32 | 0, 2 | Read the first report | 1 | 0 |

The intermediate read result stays private. Both attachments stop
with 16 possibilities and one observation to spare. Each survivor
predicts the wire **when a new report arrives**, for all three previous
actions. Whether an idle device can also signal remains open, as does
the storage type. Those uncertainties can cost an empty read.

* On the ordinary slot table `0xaaa` reads whenever the wire is high.
* On the muted slot table `0x69a` also follows a high wire, except on
  the tick after receiving data. Then it reads on low. All surviving
  models agree that a new arrival on that tick gives a low signal.

After selection the resident names a pair of experiments for the
muted slot. Keep injections at ticks 0 and 2. Skip the read at tick 2
and the wire should be high. Read and it should be low. The host ran
both on fresh devices and observed **1, 0**. The skip case was new
to this attachment. Neither result returned to the planner. A matching
pair establishes a particular effect on those inputs. It cannot say
how long the effect lasts.

## How much service did that save?

The [protocol](../reflex_lab/EFFECTS.md) crosses two abilities.
**Intervene** means the resident can ask what happens after reading.
**Feedback** means the handler can tell if its last request returned
data. Hiding feedback leaves the actual controller unchanged. Each
attachment allows up to four observations. Even with intervention off,
a probe may end with a read to learn the first available tag.

In the [comparison](reflex-lab/effects-9432cafd/comparison.csv) each
row covers all 128 modeled devices. The fixture column counts requests
during 128 continuous eleven-packet runs on hart 2. Replay counts
requests in 65,536 short streams on the host, using transitions
measured on hart 2. Each stream includes two priming callbacks and
eleven further callbacks. Empty requests count. Calibration and the
later pair tests have separate budgets.

| Slack | Intervene | Feedback | Observations | Calibration reads | Pairs tested | Fixture | Replay |
|---:|:---:|:---:|---:|---:|---:|---:|---:|
| 0 | No | No | 128 | 0 | 0 | 2,496 | 720,768 |
| 0 | No | Yes | 128 | 0 | 0 | 2,496 | 720,768 |
| 0 | Yes | No | 512 | 256 | 96 | 2,152 | 595,568 |
| 0 | Yes | Yes | 384 | 256 | 96 | 2,016 | 529,728 |
| 1 | No | No | 192 | 128 | 0 | 1,952 | 573,376 |
| 1 | No | Yes | 192 | 128 | 0 | 1,952 | 573,376 |
| 1 | Yes | No | 320 | 256 | 48 | 1,832 | 525,616 |
| 1 | Yes | Yes | 480 | 384 | 64 | 1,744 | 466,272 |

All 1,024 attachments kept multiple models possible. All delivered
the right bytes in order and on time, including the final multi-contact
report. The unmodified host [class driver](../../gate/x86/i2c_pad/pad.c)
produced the expected events. All 524,288 short replays passed. The
304 predicted changes all matched, half in each direction. Each pair
cost two additional wire observations and one intermediate read.
A missing answer and an impossible answer each stopped a separate
attachment before it could offer code.

With the original calibration interface, the completion bit alone
saved no requests in aggregate. With both abilities, replay cost fell
**26.5%** under the immediate deadline and **18.7%** with one tick
of slack. This measures service requests at the specified traffic
weights. No estimate of bus time, compute cost or energy is implied.
The [earlier study](CONTROLLER-DISCOVERY.md) used a different model
family, handler inputs and cost function.

## Could a fixed test do as well?

At budget four with intervention allowed, compare the resident with
the cheapest set of questions chosen in advance. Both still choose a
driver after receiving answers. The oracle gets the true rule from
the start and uses the same handler interface.

| Slack | Feedback | Resident | Best fixed | Oracle | Devices at oracle cost |
|---:|:---:|---:|---:|---:|---:|
| 0 | No | 595,568 | 625,248 | 584,320 | 120 |
| 0 | Yes | 529,728 | 529,728 | 529,728 | 128 |
| 1 | No | 525,616 | 525,616 | 484,160 | 100 |
| 1 | Yes | 466,272 | 477,856 | 456,352 | 104 |

With immediate service and visible feedback the **same three questions**
in the demo were optimal on all 128 controllers. With one extra tick
and visible feedback the resident began by testing storage. On a queue
it could profit from learning the wire after a nonempty read even
without a new arrival. Adapting saved 11,584 requests (2.4%) over the
best fixed set. The [budget sweep](reflex-lab/effects-9432cafd/host.csv)
includes every cap from zero to seven. At seven, all four conditions
with intervention available reach oracle cost.

Without observations the cheapest universally safe policy polls every
tick, costing 851,968 requests. Following the wire costs just 362,328
but is unsafe on 108 devices with immediate service and 96 with slack.
Even adding one read to a working rule can make a packet late.
[Controller 98](../../tests/test_reflex_effects.py) silences the wire
after an empty read. Inserting a read just before the first arrival
changes the next input to that rule.

The [resident](../../workloads/reflex-lab/examples/effects/machine.rs)
checks all reachable states under both choices of arrival, from reset
in either clock phase. This covers arbitrary length streams under the
stated model. Short primed streams determine cost. They cannot establish
safety by themselves. Table `0xf7d` on controller 42 passes all 512
but fails if a packet is ready at the very first callback. The
[host search](../reflex_lab/effect_audit.py) works backwards from
failure. The two implementations agreed on safety and, where safe,
cost for all 2,097,152 combinations of table, device, deadline and
feedback setting.

## Could the driver see the loss?

Two extra slots remember more than the last read. Each agrees with a
modeled slot on **all 64 possible calibration experiments**. The table
shows results with intervention enabled. Each deadline gave the same
outcomes. All trials with intervention disabled passed on these streams.

| Extra device | Feedback | Missed source ticks on hart 2 | Failed short streams out of 512 | First failing sources |
|---|:---:|---|---:|---|
| Quiet for two ticks after data (`stretch`) | No | None | 0 | None |
| Same | Yes | 3, 7, 12 | 284 | 0, 2 |
| Quiet after two consecutive data reads (`streak`) | No | 5 | 214 | 0, 1, 2 |
| Same | Yes | 5 | 214 | 0, 1, 2 |

On `stretch`, all four predicted pairs matched the observations,
including both trials that later lost reports. In the first failing
short run, the handler took one report at tick 1 and tried again at
tick 2. That request was empty. At tick 3 a second report was ready,
but the device was still quiet. The handler made no further requests.
On `streak`, two consecutive reads returned data. The third report
arrived silently. It also went unserved.

**After scoring**, we tested whether an observer could have recognized
these failures. Keep the clock, handler and calibration replies fixed.
Remove just the missed source packets and replay on ordinary slot 106
for `streak` or muted slot 74 for `stretch`. The [test](../../tests/test_reflex_effects.py)
requires an intact delivery on that shorter list and compares every
wire sample, request, completion and delivered source and service tick.
All six failing continuous runs and all 1,424 failing short replays
had such a match. The scorer knows when packets should have arrived.
The handler cannot tell these losses from legitimate silence on that
interface. An observer using only that history would have to flag the
successful run too.

These devices were specified before scoring and stayed outside the
planner. A [separate experiment](CONTROLLER-MEMORY.md) challenges
the memory assumption before installing a proposal. It remains open
how to handle a device that changes during service and whether any
such experiment is safe on a physical bus.

## Fewer candidate handlers

The [six-bit generator](../../workloads/reflex-lab/README.md#generate-the-candidates)
kept the same decision in every one of 8,748 combinations of task and
belief. It cost 32 extra bytes of RV64 code and data. Across four tasks
the resident evaluated 14,592 controller and table pairs in place of
1,114,112. The median of the four setup times **summed per boot**
fell from **632.1 ms to 37.7 ms** on one Linux host.

The [idea](../reflex_lab/EFFECTS.md#follow-up-after-examining-the-winners)
was to inspect a large search for a short way to generate every winning
table. We found it after examining this family. The host then compared
the smaller search with **all 4,096** tables for each belief. This
checks the exact cost and which table wins a tie. The previous
resident already skipped redundant tables when completion was hidden.

| Slack | Completion visible | Previous candidates | Now | Distinct winners | Beliefs paying more if both phases always repeat | Median setup before → now, ms |
| ---: | :---: | ---: | ---: | ---: | ---: | ---: |
| 0 | No | 256 | 9 | 9 | 0 | 17.63 → 8.24 |
| 0 | Yes | 4,096 | 45 | 31 | 0 | 180.28 → 9.43 |
| 1 | No | 256 | 12 | 12 | 661 | 31.72 → 6.47 |
| 1 | Yes | 4,096 | 48 | 34 | 601 | 394.19 → 14.15 |

The [control](reflex-lab/effects-5145e15b/candidates.csv) used only
rules that repeat a decision in both phases. It still had a safe
answer for every belief. It lost the opportunity to batch reads in
1,262 cases. Three extra rules recovered every winner. The six bits
name a candidate. The resident still carries the full belief, costs,
controller models and interpreter, and installs a 64-byte handler.

At clean commit `5145e15b` we ran [six pairs of boots](reflex-lab/effects-5145e15b/boots.json)
with QEMU 10.2.1 on a Core Ultra 7 155U. Each boot measured the host
time to start hart 1 and observe its ready breakpoint for each task.
We reversed both boot and task order in alternate pairs. This includes
gate and emulator overhead. Other experiments ran on the host. Each
compact total was below its paired original. Totals ranged from
612.2 to 768.8 ms before and 35.4 to 57.4 ms after. The loaded planner
grew from 5,496 to 5,528 bytes. Recomputing the belief split saved a
temporary array. The deepest changed stack byte went from 23,016 to
18,680 bytes below the top in every pair. This is a lower bound.

In a [full replay](reflex-lab/effects-5145e15b/run.json) the planner
image and stack depth were the only changed fields. All 1,040 trials
matched, including every failure on the two devices with longer
memory. An earlier attempt ended before writing its summary and was
repeated. The timing covers preparation only. It establishes no gain
in interrupt latency, physical performance or accuracy on other models.

Follow the [startup procedure](../../workloads/reflex-lab/README.md#generate-the-candidates).
To check the new boot after building the gate and lab, run

```sh
data=bench/results/reflex-lab/effects-5145e15b
cargo run --release --locked --manifest-path workloads/reflex-lab/Cargo.toml \
  --example effects -- --candidates | cmp - "$data/candidates.csv"
./positron bench reflex-lab --effects --check "$data/run.json"
python3 -m unittest tests.test_reflex_effects
```

## How to reproduce it

We committed the [protocol](../reflex_lab/EFFECTS.md) as `750a207f`
before scoring. The two boots used a clean checkout of `9432cafd`
with Rust 1.97.1, Python 3.14.4, GCC 15.2.0 and QEMU 10.2.1. The
44,976-byte gate and original 6,048-byte lab stayed unchanged.
The [resident planner](../../workloads/reflex-lab/examples/effects/)
replaces the original lab in hart 1's 64 KiB PMP cell. Its loaded
image occupies 5,496 bytes. The deepest changed stack byte was 23,016
bytes from the top in both runs, a lower bound on stack use. The
handler in hart 2's separate cell needs one byte of mutable state.

Each boot generated 21 distinct handlers. The gate transcript contained
26,556 calls and matching breakpoint stops. Hart 1 made four initial
builds, entered 1,042 attachments including the two refusal checks,
resumed after 2,380 replies and returned to readiness 1,038 times.
Hart 2 ran 252 individual transition checks and 21,840 continuous
callbacks. The two [summaries](reflex-lab/effects-9432cafd/run.json)
were byte-identical. Repetition checks reproducibility on the same
inputs. It adds no independent devices.

Follow the [build guide](../../workloads/reflex-lab/README.md#watch-the-operator-change-its-mind).
Use a checkout of the original planner at `dfb3f863` for the binary
comparison below. The [current guide](../../workloads/reflex-lab/README.md#generate-the-candidates)
describes the smaller search and the comparison of behavior.

```sh
data=bench/results/reflex-lab/effects-9432cafd
out=$(mktemp -d)
python3 -m bench.reflex_lab.effect_score "$data/run.json" > "$out/comparison.csv"
cmp "$out/comparison.csv" "$data/comparison.csv"
cargo run --locked --release --manifest-path workloads/reflex-lab/Cargo.toml \
  --example effects > "$out/host.csv"
cmp "$out/host.csv" "$data/host.csv"
./positron build gate reflex-lab
./positron bench reflex-lab --effects --trace --out "$out/guest" \
  --check "$data/run.json"
python3 -m unittest tests.test_reflex_effects
```

The [offline checker](../reflex_lab/effect_score.py) reconstructs the
choices, paired observations, expected handler bytes, transitions,
packet hashes, events and short replays. The full run also boots QEMU,
checks the loaded code and PMP settings, invokes the C driver on intact
streams and validates the gate transcript. It never executes bytes from
the archive. The log and its binary payloads stay in the output folder.
The comparison permits variation in the deepest changed stack byte.

Each probe in `run.json` records the question, reply, known mask and
value **before** the observation. The [guide](../../workloads/reflex-lab/README.md#can-a-read-change-the-next-notification)
explains their encoding. `selection.services` totals over all remaining
models. Use `replay.services` for the actual device. The `native` strings
begin at tick −2 and `delivered` lists source and service ticks. The
`audit` section includes the controls and best fixed questions at each
budget. Question 64 in the host sweep means stop.
