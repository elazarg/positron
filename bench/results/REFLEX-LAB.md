# Can POSITRON debug a reflex before using it?

**29 December 2026.** On the RV64 gate in QEMU, a 6,048-byte workload
inferred when to read a synthetic touchpad, generated a handler and
tried the instructions against a local model. A second hart ran the
selected bytes directly. **Six of eleven scenarios delivered the
gestures, three ended in refusal and two exposed a wrong prediction
after the trial had passed review.** The external readiness guard
blocked both early reads. A [later trial](#keeping-a-late-report-pending)
kept the third report pending and revised its timer without replaying
the first two reports. The [controller discovery trial](CONTROLLER-DISCOVERY.md)
then removed the assumption that a pending report would wait for
the reader. A second packet could replace it.

[Run one case or repeat the measurements](../../workloads/reflex-lab/README.md)
with `./positron bench reflex-lab --profile drift --trace` after building.
The [guest observations](reflex-lab/v1/run.json) record the first complete
run. A new boot matched all deterministic checks. The operator and
fixture were built from working changes on `743bd7fd`. The publishing
commit includes both. The host ran QEMU 10.2.1 and Rust 1.97.1.

## What changed the decision

In **drift**, the external controller initially needed one tick to wake
after five idle ticks. The resident measured that boundary. It ran 152
internal continuations while fixing seven mistakes. For example, a
failed transfer left a convincing header in the model's buffer. The
first handler forwarded it. The next version compared the status byte.

After rehearsal we replaced the external controller. On a separate PMP
cell, the proposed handler still requested one tick. At that time the
new controller was busy. The resident withdrew its proposal and started
over. The new table requested four ticks. Two strokes, lifts, a tap and
a simulated button report then passed through the existing class driver.

The controller changed again in **unstable**. This time it was already
ready one tick *before* the proposed time. The resident used up its
single retry and withheld the reflex. It had no general solution to a
moving target.

| Scenario | Status probes by round | Additional review samples | Internal branches | Outcome |
|---|---:|---:|---:|---|
| immediate | 16 | 3 | 116 | Zero-delay timers worked |
| sleep | 36 | 8 | 152 | One transition to a slower wake |
| stages | 34 | 16 | 254 | Four wake delays |
| reversal | 40 | 18 | 260 | Longer idle sometimes shortened the wait |
| timeout | 23 | 0 | 0 | No timely response, no candidate |
| broken | 35 | 0 | 0 | Seven received bytes for a claimed 32, no candidate |
| drift | 36 + 37 | 8 + 14 | 152 + 212 | Relearned and delivered |
| unstable | 36 + 37 | 8 + 14 | 152 + 212 | Withheld after two contradictions |
| spot | 36 | 2 | 152 | Review passed, third read blocked |
| boundaries | 36 + 36 | 8 + 8 | 152 + 152 | Same change detected and repaired |
| notch | 36 | 8 | 152 | Review passed, third read blocked |

Counts show the **Predict** run. Each round except timeout also took one
calibration transfer. The second **Split** run used its own probes and
review. It produced identical code, tables, repair histories and simulated
instruction counts. The subsequent native gesture test ran once per
accepted scenario. Each complete trial issued 17 transfers. The two
interrupted trials stopped before transfer three. These are synthetic
operations, with external gate traffic for each trial callback.

### The cost of a stronger check

In **spot** and **boundaries** a delay of three ticks after six or more
idle ticks became seven. Both cases used identical initial observations.
Checking just the next interval (five) missed it. Checking the endpoints
of both plateaus (zero, five, six and fifteen) found it. That cost six
more status samples in the first review and a fresh calibration.

In **notch**, only gap eleven changed. Both ends of the plateau still
agreed. The candidate passed review, then the independent controller
found the report pending at tick three. Two earlier packets had already
been accepted into the trial buffer. No full gesture run was credited.
The operator did not recover this interrupted stream. Checking a few
boundaries cannot establish continuing agreement at every point.

### What was actually exercised

* The [external controller](../reflex_lab/device.py) steps through
  invented idle states and a wake countdown. The [resident model](../../workloads/reflex-lab/src/pad.rs)
  uses a measured table, a queue of timed events and one sample of
  framing. Neither controller uses a recorded order of bus requests.
* The two hardware-derived layouts use the same 32-byte report length
  and ID 3 in this fixture. The packed layout uses eight bytes and ID 17.
  The guest generated two distinct code hashes. Each installed handler
  has 108 bytes of instructions and 16 delay bytes. The harness checked
  readback in the second cell and cleared the trial buffers after use.
* Each complete native trial accepted ten gesture reports and rejected
  six faulty transfers. The injected errors include values and combinations
  outside the single-bit changes used in rehearsal. A final correctly
  framed multi-contact report passed the handler. The host-compiled
  [class driver](../../gate/x86/i2c_pad/pad.c) cancelled it. Valid framing
  alone says nothing about the gesture inside.
* The adapter, power states, callbacks and all motion are synthetic. The
  [earlier fixtures](HID-TRANSFER.md) supply descriptors, movement and
  opening and closing transactions. The second hart sees a RAM register
  page. QEMU executes the handler as RV64 instructions outside the small
  interpreter. No real IRQ, hardware timing, UEFI takeover, untrusted
  firmware or physical I²C transaction was tested.

## Did modeling save external observations?

The [host sweep](reflex-lab/v1/sweep.csv) enumerated all 42,008 schedules
of 16 gaps with delays 0–7 and zero, one or two changes. Both resident
algorithms recovered every schedule. Each had to observe readiness at
the chosen tick and, where possible, its absence one tick earlier.

| Search | Total status samples | Mean per schedule |
|---|---:|---:|
| Walk from zero for each gap | 3,024,576 | 72.00 |
| Bisect each gap independently | 2,184,416 | 52.00 |
| Walk from the previous delay | 1,578,411 | 37.57 |
| Split the unresolved possibilities | 2,011,021 | 47.87 |
| Predict the previous delay and bisect after a miss | 1,506,014 | 35.85 |

Predict used **4.6% fewer** samples than walking from the previous delay.
It won 27,184 comparisons, tied 5,282 and lost 9,542. The distribution
matters. 35,700 schedules contained a decrease. On the 6,300 nonconstant
schedules that only rose, Predict used **3.5% more** samples than walking.

This measures query selection alone. The instruction simulator permits
many local trials without issuing transfers. A hand-written correct
handler could use the same queries. This experiment establishes no
advantage over that alternative in total device operations or CPU cost.

## Which mistakes did rehearsal catch?

We kept the 36 probes, one good reply and eight review samples from
one fresh **sleep** calibration fixed. The [fixture](../reflex_lab/screen.py)
supplied 15 versions of the handler and table. Two were correct. One
was the learned proposal. The other used XOR instead of subtraction
to compare bytes. The 13 deliberate mistakes were two wrong timers,
five omitted comparisons, five comparisons of just the lowest bit and
one comparison of the XOR of two fields.

On hart 1 a [3,496-byte checker](../../workloads/reflex-lab/examples/screen.rs)
replaced the learner and ran the same simulator. Hart 2 ran **all 15**
proposals directly against the same 16 independent inputs, including
those that failed rehearsal. This measures what each policy would
have admitted. The four rows reuse the same native outcomes and the
successive stages of one local check.

| Before a trial | Proposals admitted | Incorrect among those | Simulated instructions across 15 proposals |
|---|---:|---:|---:|
| No check | 15 | 13 | 0 |
| Flip the low bit in each field separately | 8 | 6 | 12,890 |
| Try all eight bits separately | 3 | 1 | 43,786 |
| Also flip the low bit in every pair of fields | 2 | 0 | 48,630 |

Both correct handlers passed every stage. With those alone, rehearsal
would have saved **zero** external trials. The first check matches the
ordinary learner. It caught the timing errors and missing comparisons.
All five weak comparisons passed because the test changed the only
bit they inspected. Changing the second bit exposed all five.

The remaining handler compared status XOR received size with 33.
It accepted both a good reply `(1, 32)` and a failed one `(0, 33)`.
Changing one field at a time always disturbed the XOR. **We added the
pair tests after seeing this failure.** They caught it for 4,844 more
simulated instructions across the batch. These are regression cases
we wrote ourselves. They give no estimate of how often a new handler
will fail. More combinations, changing device behavior and effects
across successive reports remain open.

The [measurements](reflex-lab/screen-v1/run.json) include each input
as `[gap, ready tick, fault, prefix hex]`. There were seven good replies,
the six transfer faults from the gesture trial and three more changes
to status, received size or both. Each handler has a hash of its code
followed by its table, cumulative instruction counts and 16 native
`[delay, action]` pairs. A wrong delay suppressed that completion.
No trial action reached the class driver. The first failing pass is
zero for success, 1–8 for individual bits and 9–10 for pairs one or
two positions apart around the five fields. The witness gives the
first field. A fresh boot reproduced the measurements. The experiment
used working changes on `305573fd`. The gate and learner hashes match
the first experiment.

## Keeping a late report pending

What if the timer expires and the device is still busy? In the first
**notch** trial, we stopped. In the [new trial](reflex-lab/pending-v1/run.json),
the class driver had already acknowledged two reports, including a
movement of `(-169, -190)`. The same driver process kept its state while
the operator rehearsed a continuation. **All eight recoverable streams
delivered exactly the original gesture bytes and events.** Two streams
expired at the deadline. Neither repeated the earlier movement.

We kept the calibration, boundary checks, handler and original delay
table from **notch**. Only the wake time after eleven idle ticks varied
between trials. At tick 3 the remaining possibilities were ticks 4–7 or
no reply by the deadline. The [2,440-byte checker](../../workloads/reflex-lab/examples/pending.rs)
ran on hart 1 in place of the learner. It received the busy tick and a
lateness allowance. It had no access to the actual wake time.

The operator began with a second 16-byte table that stopped immediately
when busy. It revised the table after each failed rehearsal. Hart 2 used
the original 108 bytes of instructions to consult the new table. Each
check observed the same outstanding interrupt. Only a positive response
could authorize a transfer. The retry needed no fresh interrupt or calibration.

| Allowed delay after readiness | Checks if still busy | Total extra checks in five trials | Simulated instructions per repair search | Reads when ready at ticks 4, 5, 6, 7, 8 |
|---|---|---:|---:|---|
| None | 4, 5, 6, 7 | 14 | 150 | 4, 5, 6, 7, expired |
| One tick | 5, 7 | 8 | 54 | 5, 5, 7, 7, expired |

A negative check rules out all earlier wake times. With one tick of
slack the next check can cover at most two more possible wake times.
Two checks therefore suffice for the four remaining ticks and one
cannot cover them all. This relies on readiness persisting until the
read. The device clock stands still during rehearsal. The experiment
cannot establish a physical deadline or recovery if another report
replaces this one. At expiry the harness ended the trial with two
acknowledged reports. It did not exercise hardware cancellation.

### Which tables could we reuse?

We substituted each of the other nine commands at each of the 16
entries in the one-tick plan. Hart 1 checked each proposal, including
any repairs, in 5,208 simulated instructions across the batch. Hart 2
tried each **original** table against all five possible wakes. These
720 trials stayed in the fixture. They did not feed the class driver.
The second row counts only trials the checker would have admitted
without an edit.

| Selection | Tables | Failed tables | Extra status checks | Transfers | Available reports lost | Late reads | Blocked commands |
|---|---:|---:|---:|---:|---:|---:|---:|
| Direct | 144 | 45 | 1,071 | 495 | 81 | 3 | 87 |
| After rehearsal | 99 | 0 | 792 | 396 | 0 | 0 | 0 |

These counts exclude the first busy observation per trial. A late read
exceeded the one-tick allowance. A blocked command could also lose a
report. The guard stopped invalid timer requests and nine premature read
requests. The protocol permits one transfer per interrupt, so no second
read was possible. The admitted tables all changed unreachable entries.
For this particular lookup program a direct table analysis could find
the same mistakes.

**Admission depended on the starting tick.** A request to read when
busy at tick 4 went untested from tick 3. We deliberately started the
same table at tick 4 while still busy. The guard blocked the request.
The resident repaired two entries and the same transfer succeeded at
tick 6. Reusing the earlier verdict would have been wrong.

Run [the continuation](../../workloads/reflex-lab/README.md#recover-the-third-report)
with `./positron bench reflex-lab --pending --trace`. The measurement
used working changes on `5d0e1904`. A fresh boot reproduced the full
summary byte for byte. In the archive, traces hold
`[tick, ready, command]` and repairs add the replacement command.
Each mutation gives the entry, new command, repairs, instruction count
and five outcomes in wake order. The [tests](../../tests/test_reflex_lab.py)
check each trace and independently walk the repaired tables.

## Size and time

* The 6,048-byte flat workload includes learning, event handling, the
  interpreter, synthesis and the exchange with the harness. The existing
  44,976-byte gate image stayed unchanged. Each hart had a 64 KiB PMP
  cell. The deepest changed stack fill byte was 1,744 bytes below the top.
  Untouched stack reservations are invisible to this measurement.
* A fork holds **64 bytes** including a reference to shared code. It
  copies RAM, the pending timer and modeled device state. Registers are
  temporary for one callback. The reversal trial ran 3,854 interpreted
  instructions over 49 edges and 260 continuations. Its repair loop took
  3,238 ticks of QEMU's 10 MHz clock. Gate round trips and calibration
  were outside that interval. Guest clock time is sensitive to emulation
  and scheduling.
* The [native timing runs](reflex-lab/v1/timing.csv) compiled the same
  library for Linux x86-64 on an Intel Core Ultra 7 155U. Each pass
  constructed models from the known schedules, generated and repaired
  candidates, and checked their delay tables. Pass zero warmed the
  process. The next seven took 532–554 ms, median **543 ms** for
  42,008 searches, or **12.9 µs per search**. Each pass counted
  8,864,608 continuations and 130,748,062 instruction attempts including
  EBREAK. These figures exclude learning, external checks and QEMU.

In the JSON, a probe or review sample is `[idle, age, ready]`. A repair
is `[idle, field, actual, expected]`. Field zero corrects a delay. Fields
1–5 check status, received size, length low, length high and report ID.
Native rows are `[idle, delay, injected fault, action]`, where 8 forwards
and 9 cancels. Driver events are `[dx, dy, down, tap]`. The PMP arrays
hold `pmpcell, pmpaddr0, pmpaddr1, pmpcfg0, satp`. The full gate transcript
is generated and checked locally. Only measurements are archived.
