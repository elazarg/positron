# Can a read change the next notification?

**Protocol set before scoring, 29 December 2026.** The [last experiment](../results/CONTROLLER-DISCOVERY.md#when-the-act-of-reading-changes-the-wire)
lost four packets. Calibration always ended at the first read. A
controller that silenced the next notification after returning data
was indistinguishable from a normal one. Preserve that result.

Give the resident two additional opportunities to learn. During
calibration it can act and then observe the wire on the same device.
During service its handler can see whether the last request returned
any packets. Measure the contribution of each separately. Can the
resident choose a useful intervention, give an example of the effect
it inferred, and exploit that knowledge without losing reports?

## What is unknown

Fix the source-to-readable delay at one tick to isolate feedback. There
can be one new report each tick. It enters before service. A queue
holds every unread report in order. A single slot replaces its contents
with the newest arrival. Service drains everything available. Delivery
must be exact, ordered and within zero or one tick of becoming readable,
as in [controller discovery](DISCOVERY.md).

The wire now depends on two inputs. Did a new report become readable
this tick? What happened on the previous tick? Allow **every** Boolean
function on the six combinations.

| Previous tick | No new arrival | New arrival |
|---|---:|---:|
| No request | bit 0 | bit 1 |
| Empty request | bit 2 | bit 3 |
| Request returned data | bit 4 | bit 5 |

Bit 6 chooses queue (0) or slot (1). All 128 controllers have equal
weight. The prior includes the old ordinary slot (106) and muted slot
(74). The operator receives neither their names nor special cases for
them. No device identity, future inputs or model state enter a handler.
Each attachment starts from complete uncertainty. The search may reuse
computations made before the first attachment.

## Experiments the resident may choose

Keep the **four-observation** budget. Each experiment starts with a
fresh empty device. Question bits 0–3 inject a report on each selected
tick from 0 through 3. Tag each report with its source tick plus one.
Bit 4 selects the final observation at tick 3, either the wire (0) or
the first readable tag (1, with zero for empty). An additional bit 5
requests service at tick 2, after any arrival and before continuing to
tick 3. Discard the result of this intermediate read. The resident sees
just the one final observation. Count the calibration requests as well
as the observations.

Select questions on hart 1 by predicting the results of these
experiments. A missing or inconsistent answer withholds the proposal.
Among equal service costs minimize total observations, then total
calibration requests, then question number. Permit stopping early.
Do not give the resident a list of informative questions, a desired
order or a decision tree.

After selection ask the resident for a **witness** if one is supported.
Look for the lowest numbered wire question without an intermediate
read for which all survivors agree on the bit and predict the opposite
bit with the same injections and an intermediate read. Independently
test both predictions on fresh instances. These two audit observations
come after the driver is frozen. Never feed them back into the search.
Keep the cases with no witness and any false predictions.

## How to compare drivers when actions change inputs

A handler can use one clock phase bit, the current raw wire bit, its
own previous request bit and, when enabled, one bit telling it whether
that request returned anything. The bits start at zero except for
the chosen initial clock phase. The table index is
`6 * phase + 2 * (previous_request + returned_data) + wire`.
There are 12 possible inputs. With feedback disabled, returned data
always appears as zero. The actual controller still responds to what
really happened. The handler must store its own action. It gets no tag,
arrival flag or packet count.

Check every candidate in closed loop. Its service choice determines
what the controller can signal next. Require one table safe on all
surviving models for **any length** of binary arrival stream, starting
empty with no previous request at either phase. Include the possibility
of an arrival on the first callback. Track all reachable states until
no new state is possible. Reject a lost report or an expired deadline.

For cost, start fresh and use all 256 eight-tick source patterns at
both initial phases. As before, prime at ticks −2 and −1 and run through
tick 10. The first possible arrival is at tick 1. Charge all 13 calls
including priming, since an empty read can change later signals. The
score is total service requests over those streams and the remaining
models. Break ties by the lowest unsigned table. Sampled traffic
determines cost only. Safety must hold beyond these short runs.

## Controls and evidence

* Cross the two calibration options (original 32 questions or all
  64) with the two handler interfaces (feedback hidden or visible).
  Run each condition on both deadlines and all 128 devices at budget
  four. The original questions still use the broader prior.
* Compare against polling every tick, trusting the wire, the least
  costly table with no observations, the best fixed set of questions
  and the same solver given the true controller. Report host costs
  at budgets zero through seven. A simpler strategy can win.
* Use the same optional RV64 workshop as before. Rehearse the emitted
  code in hart 1's simulator, check the actual transitions in hart 2,
  and run the eleven-packet ThinkPad fixture there through tick 18.
  Score order, deadlines, bytes and the existing C driver's events.
  Separate these executions from host replays of all short patterns.
  Independently check the questions, surviving hypotheses and selections
  against all 4,096 tables. Repeat on a fresh guest.
* Supply two other slots outside the family. Both normally signal each
  newly readable report. One suppresses the wire for **two ticks** after
  each nonempty service. The other suppresses it for one tick only
  after **two consecutive** nonempty services. Keep their failures and
  the first failing streams. Do not tune against them.

This changes the family, driver language and cost accounting. Compare
conditions within this experiment. Success would establish learning
inside a supplied one-step model of feedback. It would leave open
longer memory, changing firmware, real bus timing, physical access and
a safe way to perform these interventions on an actual device.

## Follow-up after examining the winners

Can a resident search a smaller vocabulary of handlers and keep the
entire decision for every possible belief? The [original PicoTTS
study](https://github.com/byin-cwi/pico-tts-687/tree/d512c7cd42459a43e01ce12ddee5745e445bb6f5/legacy-687)
uses a byte to select four approximate weights. Its size excludes the
runtime. The [later version](https://github.com/byin-cwi/pico-tts-687/tree/d512c7cd42459a43e01ce12ddee5745e445bb6f5)
includes synthesis code and requires NumPy and phonetic input. We
borrow the idea of generating candidates from a short index. No voice
data, external decoder or numerical approximation enters the driver.

We derived the generator by inspecting the winners. This tests a finite
domain we already know. Check every partial assignment against the
full search, including which table wins a tie. Remove the rules that
wait an entire clock phase and count the changed choices. Repeat the
original guest exercise including both out-of-family failures. Keep
the full model, observation budget and handler checks unchanged.

Count the loaded bytes including the generator, stack depth and
model evaluations. Measure host time from starting hart 1 to seeing
the ready breakpoint. Use six pairs of fresh guests, reversing order
on alternate pairs. Report the first call too. This includes port and
emulator costs. It excludes compilation, boot, upload, observations
and service. It cannot predict a physical interrupt deadline.
