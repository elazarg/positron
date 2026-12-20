# Ganglion in the disconnected x86 dashboard

**17 December 2026. QEMU only.** The [CPU worker](../operator/ganglion.h)
runs in the guest. It changes optional redraw work while a separate input
and display owner keeps the current edit. The [fixture](../operator/ganglion_demo.c)
adds synthetic delays. The [host](../ganglion.py) watches pixels and
collects the timing trace afterwards.

## Reproduce

From the repository root with the x86 dashboard build prerequisites,
QEMU, OVMF and the pinned receiver history available, run one fresh
guest per condition. Each takes about 80 seconds. Keys and boot media
are temporary. This runner has no physical mode.

Add `--monitor` to either command to see the dashboard messages on
standard error. The monitor prints the edit number, activity, evidence
and next check decoded from the screen. A fresh run writes the recording
to standard output. Verification prints a summary per file.

```sh
for accel in kvm tcg; do
  for arm in retained cleared fixed; do
    python3 -m bench.ganglion --accel "$accel" --arm "$arm" > "$accel-$arm.json"
  done
done
```

Recheck the [six recordings](ganglion/) offline. The native test also
replays the actual C policy from the recorded timings and sample ages
and compares every setting and decision.

```sh
python3 -m bench.ganglion --verify bench/results/ganglion/*.json
python3 -m unittest tests.test_ganglion
tmp=$(mktemp -d)
cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined \
  tests/native/ganglion.c -o "$tmp/test"
"$tmp/test" </dev/null
rm "$tmp/test"
rmdir "$tmp"
```

## What runs inside

The QEMU-only generation 14 uses the generation 13 dashboard sources.
A keyboard shortcut starts a local edit stream after the simulated Bluetooth
operator disconnects. The map has card 2 pinned. A three-character edit on
the local pad remains there across the exercise. The recorder reads the
pad from pixels before and after and stores only the final comparison.
The worker never sees the text.

Each 250 ms the fixture issues a numbered edit in the dashboard. The
display owner refreshes the sample age four, two or one times before
writing the number. The fixture charges each refresh a synthetic delay
using the guest clock. Required graph sampling stays with the existing
one-second meter. The decision function sees observation times, user
delay, draw cost, freshness, context and the result of any requested
timing. It receives no fault schedule or arm label beyond whether to
hold the setting fixed.

- The first 32 events train every arm at 28 ms per refresh. Two late
  draws trigger a reduction. The worker verifies a draw cost drop greater
  than 20% and checks graph freshness. It restores an ineffective setting
  or a trial that has gone a second without confirmation. A deadline is
  checked on the next observation. Native tests exercise missing evidence
  and reversal. A frozen processor cannot run this check.
- The scored minute starts a fresh task. The retained arm carries only
  its table of counts, smoothed costs and misses. The cleared arm starts
  empty. Both start at four refreshes. The fixed arm uses one refresh
  throughout, the fastest setting observed in training. The first 24
  scored edits cost 1 ms per refresh. The remaining edits cost 26 ms
  per refresh. The worker does nothing during healthy operation.
- On scored edits 27 through 34 a second, independent delay adds 55 ms
  to the fixture's input stage. A local improvement can coexist with
  late input. Ganglion requests a separate timing and displays the result
  through the dashboard's existing text fields. It rechecks the diagnosis
  after one second. The fixture removes the input delay on schedule.
- Immediately after committing edit 59 (scored edit 27), the test copies
  the pending worker state to another slot and changes its generation.
  The owner refuses the repeated edit. The new worker rejects the old
  observation and handles the current one. This is a cooperative state
  handoff within one binary. Process death, live code replacement and
  reboot remain open.

## Results

**Use one refresh for this workload.** Remembering the previous task saved
two missed deadlines and 500 ms of recovery over starting empty. The fixed
setting avoided another two misses and used the least draw time on both
accelerators. Extra refreshes had no scored benefit. Keep the diagnosis
test and look for a real tradeoff before using adaptation by default.

| Guest | Setting | Late / 240 | p95 ms | Worst ms | Recovery ms | Draw time s | Changes | Probes |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| KVM | Fixed | 8 | 26.028 | 81.043 | 2526 | 5.642 | 0 | 0 |
| KVM | Retained | 10 | 26.044 | 104.038 | 2526 | 5.871 | 1 | 2 |
| KVM | Cleared | 12 | 26.073 | 107.072 | 3026 | 6.131 | 2 | 2 |
| TCG | Fixed | 8 | 30.451 | 81.122 | 2526 | 5.720 | 0 | 0 |
| TCG | Retained | 10 | 30.881 | 104.221 | 2526 | 5.925 | 1 | 2 |
| TCG | Cleared | 12 | 30.572 | 109.759 | 3026 | 6.180 | 2 | 2 |

Latency is guest time from accepting a synthetic edit to completing its
framebuffer writes. It excludes waiting for dispatch and physical scanout.
Late means at least 50 ms. Use the nearest rank for p95. Recovery runs
from the first expensive release to the first completion after the last
miss. Draw time includes the injected cost. The independent screen reader
samples the displayed sequence and messages. It cannot time each write
or rule out changes between captures.

In the [KVM retained run](ganglion/kvm-retained.json), drawing took
104.033 ms on edit 58 and 26.011 ms on edit 59. The latter still took
81.020 ms end to end. The next probe measured 55.001 ms in the input
stage. The screen independently showed “REUSING SETTING”, “INPUT STILL
LATE” and “INPUT DELAY”. The worker kept the gain and checked the
input stage again. It diagnosed the second delay. The fixture ended it.
The fixed control made no diagnosis.

All six runs had 60 fresh CPU samples covering the 60 scored seconds.
The scorer places the first timestamp observed for each distinct sample
into one-second buckets using elapsed time minus age. The largest age
observed at an edit was 989 ms. QEMU screen captures showed every number
from 1 through 272 in order, the final pin and retained pad text. The
unchanged operator write counter and disconnected radio cover the
keyboard-initiated workload. The host still ran QEMU, supplied the initial
keystrokes and observed the screen through QMP. No model was invoked.

## Cost and limits

- One host ran KVM and TCG alongside each other. Each ran retained,
  cleared and fixed in order, once each. A preliminary KVM pilot used
  an earlier build. The schedule and scoring criteria were developed
  together. This is a reproducible demonstration on known cases. No
  conclusion about generalization follows from these six traces.
- The base was `c8c8341` with the prototype changes in the working tree.
  Recordings identify the signed body and its two additional source
  files. The charged handoff is 3,740 + 88 + 120 = 3,948 lines, including
  the workload and previous dashboard. The body uses 23,638 bytes of
  the 32 KiB bank before alignment and zero-initialized data. The two
  worker slots, counters and 272 records use 9,144 bytes of existing
  private panel storage. The learned table alone is 144 bytes per slot.
- The highest recorded decision times were 3 µs with KVM and 240 µs
  with TCG, rounded down to whole microseconds. These include guest
  timing overhead. The witness used 2.08–2.11 host CPU seconds. All
  children including the build and emulator used 81.06–81.19 CPU
  seconds per 79.6–81.0 second run. The fixture deliberately busy-waits.
  These numbers cannot establish power savings or standalone policy cost.
- The complete dashboard plus fixture and physical mouse extension exceeded
  the bank limit. Only this QEMU build substitutes a disconnected mouse.
  The loader and released dashboards are unchanged. The Predator, a
  physical keyboard or pointer under load, cold boot, GPU inference and
  an external decision maker remain untested here. See the
  [deferral plan](../operator/GANGLION.md#when-to-call-another-decision-maker).

## Which decisions can wait for a parent

20 December 2026. The [comparison specified before replay](../operator/PLACEMENT.md)
at `a16083f` separates the cost of waiting from the scope of a decision.
The [replay](../operator/placement.py) and [all 40 alignments per
trace](ganglion/placement-v1/replay.json) use the original QEMU edits
above and a separate [Predator link recording](x86-touch/wifi-linked-physical.json).
The latter supplied 40 challenge round trips in five associations. Their
median was 4.914 ms and p95 was 55.496 ms.

| Trace | Original late / 240 | Late with one round trip | Original p95 ms | p95 with one round trip, ms |
|---|---:|---:|---:|---:|
| KVM fixed | 8 | 24–26 | 26.028 | 85.329–87.130 |
| KVM cleared | 12 | 28–30 | 26.073 | 110.723–112.212 |
| KVM retained | 10 | 26–28 | 26.044 | 87.415–108.859 |
| TCG fixed | 8 | 24–26 | 30.451 | 85.406–87.378 |
| TCG cleared | 12 | 28–30 | 30.572 | 110.849–112.304 |
| TCG retained | 10 | 26–28 | 30.881 | 87.482–108.933 |

Each comparison adds the round trip to the guest time, assuming an
otherwise identical edit with no overlapping work, no queueing and
zero extra processing. Ranges are minima and maxima over cyclic offsets.
The 50 ms threshold is the original experiment's target. This is
arithmetic on independent observations. No physical edit was timed.
Actual interference, overlap, queueing and changed decisions could
change the result. An entirely local flat policy and a tree that keeps
this path local have exactly the same assumed cost.

The separate host exercise uses four **constructed** dependencies.
With the parent stalled, a controller relying on it for everything
completed zero operations. Independent leaves completed pointer motion.
A two-device group added the one action that used its pair, reaching
two of four. Giving each effect owner the necessary observations from
its peers completed all four. A single local controller that had all
three observations did just as well. All placements finished the rest
on recovery. Rebinding, incompatible firmware, stale state, a busy mouse
and a competing grant were checked as separate controls. The simulator
serializes effects. It demonstrates the dependency assumptions, without
measuring actual concurrency, communication cost or availability.

```sh
python3 -m bench.operator.placement --check bench/results/ganglion/placement-v1/replay.json
python3 -m unittest tests.test_placement
```

**Decision.** Keep routine input independent of a remote reply. Retain
a single owner for a shared effect. Introduce another local controller
when it can act on fresh evidence under a deadline its parent cannot
meet, or when it measurably reduces contention. Test a simple local
owner with direct observations first. Count handoffs, stale decisions,
CPU use and missed deadlines before and after splitting it.

## Learning the effects of controls

**20 December 2026. Six disposable QEMU boots.** A small controller
on the host learned a relationship between actions, display changes and
device reports. It predicted previously unobserved combinations. It
also made a wrong prediction on a real input dependency. Including
the visible control label corrected that mistake across two releases.

We specified the [design and controls](../operator/BODY.md) in
`11659ad` and the [input comparison](../operator/BODY.md#follow-up-with-a-real-dependency)
in `4077893`. Transferring to v0.13.4 was a follow-up after inspecting
the results. All keys, actions and UI content belong to these guests.

### Predict and plan

The [learner](../../harness/sensorimotor.py) knows a simple hypothesis.
For each operation, each output bit depends only on the corresponding
input bit. It has two entries per feature. Missing entries are unknown.
The model also learns changes to counters and expects the selection
to survive. Conflicting calibration invalidates the slot. The owner
reserves one step of a shortest plan and waits for fresh evidence
before issuing the next. We supplied the features, permitted operations
and costs. This task has eight possible visible states.

| Per boot | [KVM](ganglion/body-v1/kvm.json) | [TCG](ganglion/body-v1/tcg.json) |
|---|---:|---:|
| Calibration interventions, two starting states | 10 | 10 |
| Correct predictions on six other starting states | 30/30 | 30/30 |
| Goals reached, selection preserved | 48/48 | 48/48 |
| Commands over those goals, including six goals already met | 72 | 72 |
| Extra commands above a shortest path | 0 | 0 |
| Goals with the correct fixed table, in replay | 48 | 48 |
| Goals with an incorrectly assumed canonical order | 9 | 6 |
| Goals with only whole calibration states memorized | 6 | 6 |

A conventional driver with the right binding ties the learned controller
and needs no calibration. The two orderings were chosen to exercise
rebinding. Each replay used all 40 measured single steps. Reordering
the same features and controls in 720 ways per trace yielded 21,600
matching predictions and 34,560 shortest solutions per trace. Those
counts measure invariance to naming, with no new independent trials.

An external Tab changed the view without consuming an action. During
a real guest link interruption pixels remained observable while the
runtime report was missing. Three additional actions tested the owner
with a missing frame, an old frame and a withheld receipt. The test
adapter delayed that evidence **after** collecting it. The owner kept
each operation unresolved until the next agreeing observation. No
second effect was dispatched. The saved samples cannot distinguish
an old camera frame from a stuck display. The latter was modeled
offline, as was invalidation on rebinding.

### When the same input has different effects

Pressing P on the processor chart holds it. The first prediction on
the keyboard card was wrong in both guests. In the original dashboard
five of the six other cards have a chart. In the released desktop
only two do. We took the models taught on two cards in the original
and used them unchanged on the second build. Each pair of runs gave
the same counts per accelerator. These were **predictions of external
key events**. Only the guest fixture could send them.

| Predictor on the six other cards in both views | Original, correct / wrong / unknown | v0.13.4, correct / wrong / unknown |
|---|---:|---:|
| Expect no change | 4 / 20 / 0 | 16 / 8 / 0 |
| Keep the rule from the first chart | 20 / 4 / 0 | 8 / 16 / 0 |
| Withhold conflicting predictions | 10 / 0 / 14 | 4 / 0 / 20 |
| Include whether the action label is visible | 24 / 0 / 0 | 24 / 0 / 0 |

The [original KVM](ganglion/body-v1/kvm-context.json) and
[original TCG](ganglion/body-v1/tcg-context.json) readings include the
error. The [desktop KVM](ganglion/body-v1/kvm-desktop.json) and
[desktop TCG](ganglion/body-v1/tcg-desktop.json) reports identify
the original training trace by digest. The label comes from a guest
framebuffer, the hold bit from a runtime report. Both originate in
the same program. We chose the cue after inspecting the code. A
designer could encode this particular relationship directly.

### Recheck the body model

Run the checks from the repository root. Use a full checkout and
the x86 build prerequisites for new guests. The v0.13.4 guest also
needs the [public firmware inputs](../BOOT-CYCLE.md).
The saved observations contain extracted values, not whole screen images.

```sh
d=bench/results/ganglion/body-v1
python3 -m unittest tests.test_sensorimotor
for a in kvm tcg; do
  python3 -m bench.operator.body_check --permutations "$d/$a.json"
  python3 -m bench.operator.body_context --check "$d/$a-context.json"
  python3 -m bench.operator.body_context --check "$d/$a-desktop.json" --transfer-from "$d/$a-context.json"
done
```

To collect fresh readings, use a new directory for `d` and then run
the same loop of checks against it.

```sh
d=$(mktemp -d)
for a in kvm tcg; do
  python3 -m bench.operator.body_trial --accel "$a" > "$d/$a.json"
  python3 -m bench.operator.body_context --accel "$a" > "$d/$a-context.json"
  python3 -m bench.operator.body_context --accel "$a" --transfer-from "$d/$a-context.json" > "$d/$a-desktop.json"
done
```

There is no language model in the observation loop. The experiment
does not establish general understanding, automatic feature discovery,
independence of the sensors, real mouse failover or physical display
delivery. The local OS would need an observation path of its own to
replace the host's framebuffer reader.

## Two routes to one pointer

The [32-window trace](ganglion/pointing-v1/trace.json) used the actual
dashboard's pointer handling and rendering with simulated transfers.
Both paths moved the same tip while the other was unavailable. There
was one cancellation on removal during a press and no commit on the
late release. The card stayed selected. A missing frame, a missing
report and the cursor disappearing from a visible card all produced
different observations. The trace has a fixed script. See the
[measurement and follow-up plan](../operator/POINTING.md) for the
distinction between observing and choosing a movement. No physical
input was collected.

## Choosing between two movements

On 20 December the controller chose each next movement in a
[disposable dashboard](../operator/POINTING.md#feedback-trial). The
[test plan](../operator/POINTING.md#choosing-the-next-move) at `56e66ad`
preceded collection. The [96 runs](ganglion/pointing-v2/goals.json)
used eight arrangements and twelve conditions per arrangement. The
original 32 fixed observations also [repeated](ganglion/pointing-v2/trace.json)
with the new simulator. Only its C source digest changed.

| Controller | Verified arrivals | Unreachable | Missing evidence | Conflict | Moves requested | Waits |
|---|---:|---:|---:|---:|---:|---:|
| Learned two routes | 48 | 0 | 16 | 32 | 236 | 48 |
| Given both bindings | 48 | 0 | 16 | 32 | 236 | 48 |
| Restricted to the fastest | 40 | 8 | 16 | 32 | 196 | 48 |

The learner ran against the native process. The other two rows are
matched replays. Counts exclude the four calibration motions in each
run. A correct binding supplied in advance needs no demonstrations.
The learner requested 236 motions, of which 228 were delivered. No
position overshot the goal. Selection, pending-click state, commit and
cancellation counts and the sampled detail panel stayed unchanged.

* All eight arrangements reached the exact goal under ordinary motion,
  loss of either route, either single missing observation and delayed
  motion. Only loss of the preferred route required switching. The
  sole-route policy could not finish those eight cases.
* Under sustained loss of either observation channel the first movement
  did happen. The controller kept it unresolved and requested no more
  movements. A single follow-up reading is a simulation budget.
* Motion by the wrong input, a reset counter, a new attachment and
  an old view each left eight conflicts. The wrong input produced
  exactly the predicted pixels and coordinates. Only checking which
  counter changed distinguished it. The controller has no way to detect
  a common fault that makes all witnesses tell the same story.

GCC, Clang 21 and a GCC build with address and undefined-behavior
sanitizers reproduced the readings. The comparison tests selection
from known kinds of observations and actions. It measures no physical
latency, driver discovery, independent display output or user intention.

## When a true report is old

The [four guest boots](ganglion/report-age-v1/guests.json) returned
identical results on the 1080-row Predator and 1200-row ThinkPad
profiles under KVM and TCG. All 12 lost replies were recovered. Eight
were already out of date. A new observation matched the predicted state
12 times out of 12.

| Local key during delivery | Sample before | Sample recovered | Screen during loss | New sample |
| --- | --- | --- | --- | --- |
| P on Processor | Live | Live | P LIVE | Held |
| P again | Held | Held | P HOLD | Live |
| P on Keyboard | Live | Live | No such command | Live |

The label names the *available action*. Seeing P LIVE means the graph
is currently held. The [controller](../operator/body_context.py) used
the same four calibration examples from the earlier dashboard for each
accelerator. We chose the card and cue. The label and state report come
from the same guest. These cases test delivery and interpretation.
They provide no new evidence about learning the right features.

The [plan](../operator/BODY.md#when-a-true-report-is-old) was committed
at `84f4214`. A pilot reselected the Processor card before the second
key, which cleared the hold. We removed that selection to measure both
directions. The recorded [runner](../operator/report_age.py) reads the
old report, holds its reply back, injects the key, samples the screen
and signals a connection loss. The normal operator reconnects. The
fixture compares the two requests and replies byte for byte. Across
five passive reads it checks the same sequence and receipt. The first
report advances NEXT once in total. Each new sample advances it once
more. The trace retains the readings and sequence numbers. No private
packets, keys or screen images are published.

The controller now treats recovery as evidence about an earlier
request. Only the known read-only dashboard selection report gets
a new request. If that also needs a retry, the operator reports an
unknown selection. A received report can still age before use. Never
assume a new driver report is harmless.

### Reproduce the report comparison

Use the [touch build prerequisites](../../gate/x86/touch/README.md#run-the-checks),
the measured Intel firmware inputs and a full Git checkout. Both
accelerators are required for a fresh run. The second command needs
only the recorded observations.

```sh
python3 -m bench.operator.report_age
python3 -m bench.operator.report_age --replay bench/results/ganglion/report-age-v1/guests.json
python3 -m unittest tests.test_report_age tests.test_touch_reports
```

Use `--record` with an unused path to retain a new measurement. The
guest-only v0.13.5-dev build has receiver `8b04ccb73df73e57`, uses the
v0.13.4 generation 13 runtime and checks all 25 service addresses.
The build counts 3,955 distinct lines, including the mouse generator.
The temporary signing key, virtual disk and firmware copies remain local
to the rehearsal. This exercise boots the desktop directly. It does
not test a boot manager update, actual radios or physical input.

## Finding a cue from the consequences of an action

The host learner found **one predictive location among 30,000 samples**
on the dashboard. It received four P key demonstrations, the pictures
and the chart's held bit. We supplied the command, the bit to predict
and the rule for comparing examples. We withheld the card numbers,
the glyphs and the location of the action label from the learner.

The [plan](../operator/BODY.md#can-an-action-tell-us-where-to-look)
preceded the new screen captures. Both calibrations found the same
sample at logical (556, 480), on the letter P. Its color picked out
three transitions. We identified this location on the interface
after fitting the tables.

| Observed RGB | Held before | Predicted after P | Meaning on this build |
|---|---:|---:|---|
| `69e2f4` | 0 | 1 | Hold the chart |
| `ffca75` | 1 | 0 | Resume it |
| `0a2030` | 0 | 0 | No chart action here |

### Transfer to a changed dashboard

Each accelerator first booted the earlier generation 13 dashboard for
calibration on cards 2 and 4. The six other cards included five with
charts in the earlier build. Only two still have charts in the
sequenced desktop preview. The host used the frozen tables on both
laptop profiles, two views per profile and two key events per card.
Predictions came before the fixture sent each event. The learner never
pressed a key. Only the separate reference predictor knew how to read
the label.

All four test boots had the following counts **per boot**. A second
six-boot run reproduced the table and the learned associations.
Of 156 sampled pictures including calibration, 79 changed between
runs. The repeated inputs exercise one dashboard design.

| Before each of 24 key events | Correct | Wrong | Unknown |
|---|---:|---:|---:|
| Retain the current bit | 16 | 8 | 0 |
| Learn transitions from the bit alone | 4 | 0 | 20 |
| Read the label at its known location | 24 | 0 | 0 |
| Learn a cue from RGB samples | 24 | 0 | 0 |
| Withhold the learned sample | 0 | 0 | 24 |

A second test on replay substituted the **last picture of the previous
card** before the first key event on the new selection. The current bit
was correct in all eleven substitutions per boot. The learner made
eight wrong predictions and three right ones. Comparing the selection
attached to the picture with the current selection caught all eleven
and left all eleven unanswered. The operator would need a fresh image
to proceed. This check assumes trustworthy selection information from
the fixture. It cannot detect an old picture of the same card.

A single changed sample can make this learner useless. The input
handler and renderer share a program. We selected a task already known
to have a visible cue, chose a grid and tested related layouts. A
different theme, translation or resolution may break the relationship.
We measured conditional prediction, with no claim that the pixel causes
the effect or that the model understands pictures generally.

### Replay or collect new grids

To [export a single web page](../operator/cue_replay.py), choose a new
filename and run the command below. Open the printed file URL in a recent
Chrome with JavaScript enabled. The page needs no server, network or
connected machine. The exporter checks the first recording, replays its
predictions and embeds the sampled images. It leaves existing files alone.

```sh
python3 -m bench.operator.cue_replay build/ganglion-replay.html
```

Start on **Map · Display** with **First** selected. **Previous card**
substitutes the last picture of the wired mouse card. The controller
predicts no change, yet the report shows that the chart paused. Check
the selection to see why the operator should wait here. **Hide cue**
removes just the learned sample. Expand the four demonstrations to see
which transitions it distinguished. The labels help the reader interpret
the recording. Only the sampled colors and the bit reached the learner.

The [first recording](ganglion/visual-cue-v1/guests.json.xz) and
[repeat](ganglion/visual-cue-v1/repeat.json.xz) contain the sampled RGB
grids as hex strings, selections, reference labels, report sequences
and predictions. Each picture is 240 by 125 samples, row major.
The [learner](../../harness/visible_effect.py) fits reversible transitions
with a one-to-one color association. The [trial](../operator/visual_cue.py)
checks the builds, calibration, sequence progression and forecast for
every step. It recounts misses and abstentions.

```sh
d=bench/results/ganglion/visual-cue-v1
python3 -m bench.operator.visual_cue --replay "$d/guests.json.xz"
python3 -m bench.operator.visual_cue --replay "$d/repeat.json.xz"
python3 -m unittest tests.test_visual_cue tests.test_cue_replay tests.test_report_age tests.test_sensorimotor
```

For new boots use the same guest prerequisites as the
[report comparison](#reproduce-the-report-comparison). Run
`python3 -m bench.operator.visual_cue` to compare counts or pass
`--record` with an unused path ending in `.json.xz`. All keyboards,
framebuffers and radio links in this experiment belong to QEMU.

## When the reply outlives the driver

A Wi-Fi report answered correctly even though its driver had stopped.
In the [first four guest boots](ganglion/report-owner-v1/before.json)
all **16 recovered replies** came back after the program supplying
them had given way to the dashboard. A caller that relied on the reply
alone could have continued against a different program. We stopped
the fixture at the interrupted request each time.

The [Wi-Fi caller](../wifi_board.py) now asks the receiver which
program is active after a retried PAD2 report. The resident record,
sequence and receipt must still agree. No other driver report is
required. If that check fails, the caller retains the earlier observation
and stops issuing commands in that trial. This also avoids cancelling
work belonging to a successor. An unavailable readback leaves the
program unconfirmed. Earlier PAD1 builds lack sequenced driver receipts.

| Per four boots | First observation | [With the owner check](ganglion/report-owner-v1/guests.json) |
|---|---:|---:|
| Loader activations | 20 | 20 |
| Uninterrupted reports with the loader still active | 40 | 40 |
| Lost replies recovered after dashboard restoration | 16 | 16 |
| Owner check stopped the caller at the interrupted page | Fixture stopped manually | 16 |
| Fresh dashboard readings matched the starting selection | 20 | 20 |

### What was observed

The [plan](../operator/BODY.md#which-program-answered) used the two laptop
profiles under KVM and TCG. Each boot included one uninterrupted activation
of the original version 27 loader and four more with one lost reply each.
The uninterrupted activation requested pages 24 through 27 in order.
The other four used the same prefix through the interrupted page.
The first trial observed the receiver after the report. The second
used the production caller's decision and checked the sequence count
for an extra dispatch or cancellation.

The fixture compared both requests and responses in memory. Each
interrupted report needed one transport retry and one reconnect.
The sequence advanced once. The resident record now named generation
13, with no trial or staged bytes. A fresh version check and the
Processor selection agreed with the initial dashboard. The recordings
retain counts, stage, body length, whether the body was zero, public
resident metadata and the selections. The private receipts, packets
and full response bodies are absent. An independent [native callback
test](../../tests/test_touch_reports.py) counts actual driver invocations.

Each guest used a fresh signing key and full 2,628-byte program uploads.
The preview stays outside the physical release list. The guests lack
Wi-Fi hardware and the loader stayed at stage zero. This tests
**program identity and message recovery**. A restored dashboard gives
no evidence that a physical transfer stopped or that DMA pages can be
reused. A reconnect with live traffic remains untested.

### Repeat the interruption

```sh
python3 -m bench.operator.report_owner --replay
python3 -m unittest tests.test_report_owner tests.test_touch_reports tests.test_wifi_receipts
python3 -m bench.operator.report_owner
```

Only the last command runs fresh guests. It needs the
[desktop prerequisites](#reproduce-the-report-comparison). Pass
`--record` with an unused path for new evidence. The current controller
can reproduce the second matrix. Replay the first from its archive.
