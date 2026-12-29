# When can a small handler trust a quiet wire?

**29 December 2026.** An RV64 resident proposed a handler, simulated
its instructions and then produced an experiment that would make
those instructions miss a report. It kept the earlier observations
and changed the decision after a successful read. The revised handler
delivered all eleven reports on time. Both versions occupy 64 bytes.

The two [previous failures](READ-EFFECTS.md#could-the-driver-see-the-loss)
looked like successful service on fewer arrivals. We could expose them
before installation by controlling the arrivals and varying one earlier
action. These are resettable synthetic devices in QEMU. We have no
corresponding procedure for a laptop's firmware.

## The ninth observation

Run the [two-device demo](../../workloads/reflex-lab/README.md#when-does-a-driver-need-a-longer-history)
and find **streak, Revise at 9**. A source packet takes one tick to
become readable. The last of the three questions from the previous
study was number 37. The resident initially proposed table `0xaaa`,
which requests service on a high wire. Look what happens when we vary
the history before the last read.

| Question | Inject at ticks | Read at tick 1 | Read at tick 2 | Wire at tick 3 | Proposed action |
|---:|---|---|---|---:|---|
| 37 | 0, 2 | Skip | Data | 1 | Read |
| 102 | 1, 2 | Empty | Data | 1 | Read |
| 103 | 0, 1, 2 | Data | Data | 0 | Skip |

A packet is ready at tick 3 in all three cases. The adapter discards
the earlier read results. The resident knows what it arranged and
receives only the final wire bit. Question **103** is the ninth and
last one it asks here. Hart 1 reports it as the first observation
where its simulated proposal would skip a ready packet.

The handler sees the last outcome but cannot see the one before it.
Given that the last request returned data, **either signal can accompany
an arrival**. Table `0xeba` reads on both in that case. After a skipped
or empty read it still follows the high signal. It uses the same one
bit of local state and one external completion bit as before.

On the other device, **stretch**, question 69 contradicts question
4. Both skip at tick 2. After a successful read at tick 1 the wire
is still low at tick 3. Questions 36 and 101 show a similar conflict
after an empty read. Table `0x7df` therefore polls after either a skip
or an empty read and reads on low after data. It makes 21 requests
on this fixture, exactly the cost of polling every tick.

The resident chose the least numbered experiment for each history, so
the injections can differ too. In a [separate check](../../tests/test_reflex_memory.py)
we held the sources fixed and changed **only the read at tick 1**.
Questions 39 and 103 both inject at 0, 1 and 2 and read at 2. On
`streak` the wire changed from 1 to 0. On the ordinary slot it stayed
high. Questions 5 and 69 both inject at 0 and 2 and skip at 2. The
wire changed from 1 to 0 on `stretch` and stayed high on the muted
slot. Those extra controls supplied no evidence to the planner.

## Spending four observations

Under the [protocol](../reflex_lab/MEMORY.md), the signal for a new
arrival can depend on either of the last two service outcomes. There
are nine pairs. For **each** last outcome a handler may skip on one
wire value only if all three possible older outcomes predict the
other value on arrival. This local requirement includes histories that
may be unreachable under a particular driver. It permits an immediate
delivery argument of any length. Every arrival requests service
before another packet can replace it, regardless of quiet behavior.

The earlier three questions sample a different last outcome each
time. With one more observation, none of the three groups can be
completed. A resident starting with those questions chooses to stop
and poll every tick. It has learned three bits with no service savings.

**Planning from scratch** at the same budget starts with questions
36 and 100. Both end after an empty read. If they disagree, the
resident stops at two. If they agree, question 101 tests the remaining
case. It can now skip on one signal after an empty read on 128 of the
512 arrival maps. The other 384 receive a polling rule. It never
needs the fourth question. A fixed list of all three tests saves the
same number of requests, using 1,536 observations across the maps
instead of 1,280.

## Cost across all controllers

There are 512 ways to signal an arrival and, independently, 512 ways
to signal when nothing arrived. Weight each pair equally. Score each
on 256 short source streams at two initial phases including priming
and trailing ticks. That gives 134,217,728 streams of 13 callbacks.
Count each service request once even if it returns nothing. Calibration
requests are separate. These are **host calculations**, distinct
from the guest measurements below.

| Observation cap | Plan from scratch | Begin with previous three | Best fixed set |
|---:|---:|---:|---:|
| 0–2 | 1,744,830,464 | — | 1,744,830,464 |
| 3–4 | 1,671,430,144 | 1,744,830,464 | 1,671,430,144 |
| 5 | 1,637,842,944 | 1,671,430,144 | 1,671,430,144 |
| 6 | 1,605,868,544 | 1,637,842,944 | 1,605,868,544 |
| 7 | 1,596,808,192 | 1,596,808,192 | 1,605,868,544 |
| 8 | 1,577,272,320 | 1,577,272,320 | 1,605,868,544 |
| 9 | 1,567,229,952 | 1,567,229,952 | 1,567,229,952 |

The [sweep](reflex-lab/memory-03716ae3/host.csv) counts observations
and calibration reads once per arrival map. Compared with polling,
planning at four saves **4.2%** of service requests. A budget of nine
saves **10.2%**. The original three-question rule would spend only
911,782,528 requests, failing 86,261,504 streams (64.3%). The objective
requires every possible arrival to be covered. It counts no CPU time,
bus latency, cost of sampling the signal or physical reset cost.

The [resident](../../workloads/reflex-lab/examples/memory/plan.rs)
stores ten rows of 125 question numbers. For each last outcome it
needs only the number of agreeing replies (zero to three) or the
fact of disagreement to plan the next question. It keeps the actual
answers in two nine-bit masks. The [independent host check](../reflex_lab/memory_audit.py)
uses sets of 512 possible arrival maps, considers all 27 phase-independent
rules that could cover an arrival and simulates each quiet map. All
8,704 paths across budgets and strategies agreed on the questions,
belief, tables, counterexample and cost.

## Which rules changed in the guest?

On each boot hart 1 started fresh for all 512 arrival maps at both
settings below. The actual slot's idle wire was always low. The
resident had no access to that fact or the map number. Hart 2 ran
each final proposal continuously on the eleven-packet fixture. The
host ran the two controls and replayed all 512 primed streams using
each measured table. The [comparison](reflex-lab/memory-03716ae3/comparison.csv)
separates that slice from the computation over all idle signals.

| Strategy | Fixture requests | Failed fixtures of 512 | Short requests | Failed short streams of 262,144 |
|---|---:|---:|---:|---:|
| Plan at four | 10,624 | 0 | 3,291,392 | 0 |
| Revise at nine | 10,056 | 0 | 3,083,616 | 0 |
| Earlier proposal on host | 6,682 | 440 | 1,830,740 | 167,560 |
| Poll every tick on host | 10,752 | 0 | 3,407,872 | 0 |

All 1,024 modeled continuous trials delivered the right bytes in order
and on time. Each intact stream reached the unchanged host class driver
and produced the expected events. The two strategies had different
budgets. Use the [host sweep](#cost-across-all-controllers) to
compare them at equal budgets.

**504 of 512** revisions produced a counterexample to the initial
proposal. Eight controllers kept their original rule. On 216 the
resident resorted to polling on every input. It took six to nine
observations, averaging 7.5. A fixed list of all nine questions tied
the service cost. On two separate trials we supplied three valid
replies, then a missing answer or an impossible one. Both ended
without releasing the proposed code.

A contradiction does not mean that the earlier driver must fail on
the particular stream we played. In a [post-run check](../../tests/test_reflex_memory.py)
we explored all reachable histories from reset. On 48 of the changed
maps, the original rule could handle **every** stream if the idle wire
stayed low. On each there was another possible idle rule under which
it failed. No probe distinguished those idle rules. Across all 262,144
combinations the original rule was safe from reset on 11,184. The
revised rules passed this check on every combination.

## A longer history escapes

The extra device suppresses an arrival notification after **three**
consecutive nonempty reads. Every probe allows at most two reads
before the final sample. The device therefore gives the same replies
as the ordinary slot on every possible probe.

Both guest trials delivered all eleven packets. The revised rule
needed only eleven requests. The first missed report appears in a
different stream. Inject at ticks 0, 1, 2 and 3. The driver takes
three reports at ticks 1 through 3. The fourth arrives on a quiet
wire at tick 4 and the handler never asks for it. Table `0xaaa`
failed **96 of 512** short replays. The four-observation strategy
used table `0xefb`, took 19 requests on the continuous fixture and
passed all 512 short replays here. More observations under a mistaken
memory bound can remove a useful precaution.

The experiment supplies a fixed family, a deadline, detailed control
of injections and a reliable reset. The operator can disprove a
specific prediction and keep a working rule for the other cases.
It still has no way to establish an unknown upper bound on a real
device's memory from these finite observations.

## How to reproduce it

The [protocol](../reflex_lab/MEMORY.md) was committed as `7e08c9c1`
before scoring. The measurements used a clean checkout of `03716ae3`,
Rust 1.97.1, GCC 15.2.0, Python 3.14.4 and QEMU 10.2.1.
The gate and original lab stayed at 44,976 and 6,048 bytes. The
replacement planner occupied 5,368 bytes in hart 1's 64 KiB PMP
cell. Both runs changed stack bytes as deep as 5,424 bytes below the
top of the cell. That gives a lower bound on stack use.

Two fresh boots produced byte-identical summaries. Each gate log
contained 29,066 calls with matching breakpoint stops. Hart 1 built
the search once and handled 1,028 attachments including the refusals.
It received 5,140 probe replies. In a separate 64 KiB PMP cell hart 2
ran all twelve transitions of each of 27 distinct handlers and 21,546
continuous callbacks. A second boot tests reproducibility on the same
devices. It adds no new histories.

Follow the [build guide](../../workloads/reflex-lab/README.md#watch-the-operator-change-its-mind)
and run these commands from a checkout containing this report.

```sh
data=bench/results/reflex-lab/memory-03716ae3
out=$(mktemp -d)
python3 -m bench.reflex_lab.memory_score "$data/run.json" > "$out/comparison.csv"
cmp "$out/comparison.csv" "$data/comparison.csv"
cargo run --release --locked --manifest-path workloads/reflex-lab/Cargo.toml \
  --example memory > "$out/host.csv"
cmp "$out/host.csv" "$data/host.csv"
./positron build gate reflex-lab
./positron bench reflex-lab --memory --trace --out "$out/guest" \
  --check "$data/run.json"
python3 -m unittest tests.test_reflex_memory
```

The [offline check](../reflex_lab/memory_score.py) reconstructs
each decision, table and expected transition, packet hash, event
sequence, short replay and earlier proposal. Repeating the guest
also checks PMP, the loaded instructions, register transitions and
the gate transcript. It never executes bytes from the recording.
The raw transcript stays in the output directory.

In [run.json](reflex-lab/memory-03716ae3/run.json), each probe records
the question, reply, known mask and value before the observation.
The nine-bit masks describe the arrival rule. `counterexample` names
the first probe that defeated the interpreted original proposal. Zero
means none or no original proposal. `selection.services` is the total
over the surviving arrival maps and **all** quiet maps. For the tested
device use `native` and `replay`. The `legacy` entries retain failures
on the host. The audit includes the best fixed questions at every
budget. Question 127 in the host sweep means stop.
