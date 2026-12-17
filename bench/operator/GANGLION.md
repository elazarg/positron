# How much should Ganglion decide locally?

**Recommendation, 17 December 2026.** Start with a small CPU controller
that can handle a new combination of familiar problems while disconnected.
Give it one active goal, a short history and the ability to test one change
at a time. Let it learn which setting works here. Keep the ThinkPad for
interpreting new requests, developing new actions and testing candidate rules.
The [first CPU prototype](../results/GANGLION.md) runs inside the x86
dashboard in QEMU. It makes the redraw decision below. The wider
[resident experiment](RESIDENT.md) remains open.

## What we can build on

- **Predator.** The [input loop](../../gate/x86/touch/observer.c) already
  cancels a pending mouse action on loss. The [map](../../gate/x86/touch/focus.h)
  keeps the pin, five sample windows, gaps and sample age. The
  [progress writer](../../protocols/progress.md) and the
  [replacement supervisor](../results/X86-BLE.md#dashboard-supervisor-replacement)
  still run on the ThinkPad. The latter recovered six lost replies in
  twelve physical trials. Independent screen checks ran in QEMU.
- **RISC-V in QEMU.** The [resident script](../results/OPERATOR-E4-RESIDENT.md)
  matched the current Python policy on 961/961 replay decisions and on
  54/54 comparable live decisions. Replay took 178 µs median and 238 µs
  p95 in guest time. This establishes that we can move the decision
  function. It had no authority to act. Predator timing is open.

## Capabilities in order

1. **Remember the user's task across interruptions.** Keep the committed
   selection, cursor and text with their existing owner. Let Ganglion track
   the goal, owner generation, last event, pending effect and last confirmed
   result. After replacement, repeat a pending action only if the owner
   can establish it never ran.
   Input, cancellation and redraw continue even if Ganglion stops.
2. **Know what is still observable.** Track age and origin per reading.
   A quiet mouse with a fresh poll, a detached mouse and a dead observer can
   all produce zero new motion. Check port state and poll progress before
   changing devices. Show the last verified result, its age and the next
   check locally. A stale host report cannot establish current progress.
3. **Tell a partial repair from a failed one.** Record two predictions
   before acting. What should change in the component? What should the user
   experience? Compare fresh windows under the applied revision, as the
   [worker](e0_worker.py) already does when judging the current profile.
   If drawing gets cheaper but input still lags, preserve the gain while
   checking input timing. Undo a harmful change. If evidence runs out,
   stop the trial at its deadline and report the unresolved effect.
4. **Learn the cheapest setting that meets the goal.** Start with a few
   choices for optional redraw work. Keep counts, smoothed draw cost and
   deadline misses by view and input activity. Change only after a sustained
   miss, allow time to settle and retire stale estimates after a version
   change. Healthy work should incur no experiments. Keep the learned table
   only if it beats a tuned fixed policy and the same controller with its
   memory cleared. The [earlier online learning experiment](../results/OPTIMIZE.md#what-the-comparisons-establish)
   left the comparison with the best fixed alternative open.
5. **Learn which observation to request next.** Consider this once traces
   show recurring ambiguity. Rank cheap probes by how often they change a
   decision and what they cost. Compare a table, a shallow tree and a tiny
   neural network on unseen combinations. If the installed actions cannot
   resolve the task, preserve the evidence for the ThinkPad. A new rule
   should come back with its trigger, prediction, expiry and undo action.

The [existing division of work](../../DESIGN.md#51-the-two-timescales--compiling-intelligence-into-mechanism)
allows all of this in replaceable operator code. No new gate service or
per-click consultation is needed.

## Why diagnosis comes before a better classifier

Consider the [E3 service trials](../results/OPERATOR-E3.md#result-on-the-revised-supervisor).
The first four-second window exceeded 12 ms p95 in all 135 degraded starts
and none of the 30 healthy starts. The experiment checked the starting
condition and the initial inspection mode also separated the groups.
These are repeats of 11 scenarios including 45 subsequently invalid model
trials. The split describes a useful wake-up signal for this workload.
It gives no estimate of accuracy on new incidents.

Now restrict the count to the 45 valid scripted trials that started
degraded. Each cell shows **eventual client passes / trials**. The columns
describe whether the [scorer](e0_score.py) found fresh application progress
samples in every required interval of the second window.

| Second window client p95 | Progress covered | Progress had a gap | All |
|---|---:|---:|---:|
| At most 12 ms | 10/10 | — | 10/10 |
| Over 12 ms | 0/5 | 10/10 | 10/15 |
| No numeric p95 | 1/11 | 9/9 | 10/20 |
| Total | 11/26 | 19/19 | 30/45 |

Twenty of the 30 successes still looked slow or unmeasurable in window
two. That window can overlap a change or restart. The gap may simply
identify the kind of interruption in this schedule. Neither a gap nor
waiting is a demonstrated remedy. The 15 failures involved a client path
cut or transient slow disk. The script undid a useful inspection change
and escalated. Test whether measuring the local effect separately lets
us retain that improvement and find the second cause. Vary observer loss
independently of service failure and use only evidence available at the
time of each decision.

<details>
<summary>Reproduce the counts from the repository root</summary>

```sh
python3 - <<'PY'
from collections import Counter
import json
import lzma

with open("bench/operator/e3_incidents.json") as f:
    cases = {c["name"]: c for c in json.load(f)["incidents"]}
with lzma.open("bench/results/operator-e3/blind/summary.json.xz") as f:
    trials = json.load(f)["trials"]

starts, outcomes = Counter(), Counter()
for trial in trials:
    case = cases[trial["incident"]]
    n = trial["score"]["numbers"]
    first, second = n["p95_ms"][:2]
    initial = case["initial_service"]
    starts[initial, case["profile"]["mode"], first > 12] += 1
    if trial["arm"] != "controller" or initial != "degraded":
        continue
    assert trial["valid"]
    latency = "none" if second is None else "over" if second > 12 else "within"
    outcomes[latency, n["monitoring_marks"][1], trial["verdicts"]["client"]] += 1
print(starts)
print(outcomes)
PY
```

</details>

## When learning or a GPU would help

The E3 Qwen 1.5B worker returned `WAIT` on 275/275 calls. Fresh CPU
inference took 9.37 seconds at the median against a four-second window.
The intended disturbance depended on starting a repair, so all 45 degraded
model trials missed it. This result applies to that worker and prompt.
A faster identical answer would still leave the repair unstarted.

For comparison, a table with four contexts (map or panel, active or idle)
and three redraw settings costs 144 bytes for three 32-bit values per
entry. The controller can use those observations directly. A neural
predictor earns its place if it makes good choices in unfamiliar contexts
where the table has too little history.

For example, 12 timing and freshness features, 16 hidden units and four
scores (check poll progress, check draw cost, refresh the observer or wait) need 256
multiply-accumulates per decision. With int8 weights and int32 biases
that is 256 + 80 = 336 bytes before scales, workspace and code. Train
off-device and test CPU inference first. Score time to a correct decision,
unnecessary probes and user outcomes. Repeated windows from the same
incident belong on the same side of a training/test split.

[Generation 13](../results/X86-BLE.md#wi-fi-card-and-pin) used 21,854 of
32,768 body bytes and 3,740 of 4,000 source lines. The last handoff cost
3,948 lines because both versions counted. Rebuild and measure the next
handoff before assuming any controller fits. The [GPU demonstration](../results/GPU-ONCE.md)
wrote one word on a Linux-managed ThinkPad GPU. Predator inference remains
unmeasured. Reconsider GPU work for sustained tasks such as vision or
speech if CPU measurements miss the goal. Include setup, data movement,
idle cost and interference with input in that comparison.

### When to call another decision maker

Separate the choice of an expert from where it runs. Moving the same
predictor from CPU to GPU changes its execution cost. Asking a different
model or the ThinkPad for help can also change the answer.

Use [learning to defer](https://proceedings.mlr.press/v119/mozannar20b.html)
to frame the latter decision. [Jitkrittum et al.](https://proceedings.neurips.cc/paper_files/paper/2023/hash/1f09e1ee5035a4c3fe38a5681cae5815-Abstract-Conference.html)
describe when a confidence threshold misses the strengths and errors of
the next specialist. [FrugalGPT](https://arxiv.org/abs/2305.05176) gives
an example of a cost-aware cascade for language models. These papers
motivate the comparison. Their benchmarks give us no measured benefit
for a POSITRON repair.

- **Today** the CPU can ask for a timing, identify a delay, or mark the
  case as needing advice. It continues serving input. No request leaves
  the guest. The trace records the result for later review.
- **Next** replay the same unresolved cases through each available
  specialist without applying its answers. Use the [existing worker
  profiles](README.md#a-worker-changes-its-own-profile) for eligibility,
  timing and memory. Include queue, GPU startup and transfer time.
  Compare how often each expert corrects a local mistake and how often
  it spoils a good answer. Test proposed effects separately in emulation.
- **Only after measuring** consider a route when the expected reduction
  in task failures justifies the extra cost and the answer can arrive
  before the decision expires. Skip unavailable routes. Recheck the
  event and revision on return. Keep a local fallback when nobody fits.
  A missing observation calls for a measurement first. More computation
  cannot establish whether an unobserved edit landed.

## First decision to test

Run the [disconnected minute](RESIDENT.md#decide-whether-to-keep-it) in
emulation first. Keep an edit open and the graph pinned. Make optional
monitoring expensive, then delay input independently. The current
[meter](../../gate/x86/touch/performance.h) already samples about once a
second. Reduce optional painting or extra probes while preserving the
required sample. Use the same local decision rule on every run.

| After reducing optional work | What Ganglion should do |
|---|---|
| Draw cost and input delay fall, graph stays fresh | Keep the setting and remember its cost. |
| Draw cost falls, graph stays fresh, input is still late | Keep the gain for the rest of the trial and measure time between input polls. |
| The change loses required graph updates | Restore the previous setting and tell the user why. |
| The observer stops reporting | Mark the result unknown, check the observer and expire the trial on schedule. |

The second case can use the existing public progress format. Run this
example in monitor mode without contacting the Predator.

```sh
python3 -m bench.operator.progress <<'EOF'
{"v":1,"seq":1,"source":"Demo","state":"running","now":"Input still late","evidence":"Draw cost fell, graph fresh","next":"Check pad polls"}
EOF
```

Compare a tuned fixed setting, the controller with fresh memory and the
controller with retained memory. Change load and timing on the next run.
Include a healthy control and interrupt the controller during an edit.
Require zero host calls, no lost or duplicate edits, a real sample each
second while the source is available and p95 below 50 ms from input receipt
to framebuffer completion. Check the visible edit independently. Measure
time to recovery, worst pause and CPU cost. If the fixed setting wins or
ties, ship that setting and keep the simpler controller.
