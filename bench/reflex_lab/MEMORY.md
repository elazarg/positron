# How much history must the driver trust?

**Protocol set before scoring, 29 December 2026.** The [read experiment](../results/READ-EFFECTS.md#could-the-driver-see-the-loss)
found losses that look exactly like successful service on fewer
reports. The two troublesome slots remember a second read outcome.
Leave the previous trials intact. Give the resident one more chance
to **act** inside each disposable experiment. Keep the deployed
interface and instruction template unchanged.

Can the resident construct a test that would disprove its earlier
rule, keep the useful parts of the rule, and explain which inputs
still need unconditional service? What can it do with the original
four observations if it plans for the longer memory from the start?

## Contract

Use one single slot, one tick from injection to readability, immediate
delivery and visible completion, as in the [earlier protocol](EFFECTS.md).
A request still drains the slot. Call the three possible service
outcomes skip (0), empty (1) and data (2). Both past outcomes start at
zero. For each pair of past outcomes the device has **two** unknown
wire bits. One applies on an arrival and one on a quiet tick. Allow
all 262,144 functions with equal weight. Index each nine-bit map by
`3 * older + last`. A device may behave differently after a service
even when its result was discarded.

Each experiment starts fresh. Allow injection at ticks 0, 1 and 2
using bits 0–2 of the question. Always inject at tick 2 so a report
is ready at tick 3. Bits 6 and 5 permit reads at ticks 1 and 2
respectively. Discard both results and return just the wire at tick 3.
Derive the history from the injections and reads. One observation
settles one arrival bit. Keep quiet behavior uncertain. Withhold on
a missing or impossible reply.

The 64-byte handler knows the last outcome from its own previous
request and the completion bit. It cannot see the older outcome.
Use the same decision in both clock phases. Require each decision
to cover **every** older outcome and possible arrival signal in the
remaining belief. If all three arrival bits for the last outcome
agree, the handler may skip on the opposite signal. If a bit remains
unknown or two disagree, read on both signals. This local guarantee
allows any starting history. It can cost more than reasoning from a
particular reachable reset state. The exact cost still depends on
the sequence of actions and subsequent signals.

## Comparisons

* **Revise** begins with the three questions (4, 36, 37) that were
  optimal with one tick of memory and immediate service. Rehearse the
  corresponding one-step proposal. A conflicting observation for
  the same last outcome refutes every one-step explanation. Retain
  the observations. Make the final proposal cover the longer history.
* **Plan** starts with all bits unknown and may spend its observations
  in any order. In both cases minimize total service cost over surviving
  devices. Allow polling even when skipping is permitted. Break ties
  in favor of fewer observations, fewer calibration reads and lower
  question number. Break ties between drivers by the lower table.
  Stop when no further experiment is worth its cost under this ordering.
* Compare against polling, the best fixed set chosen before replies,
  and the original three-question driver with no further checks.
  Preserve failures. Compare all budgets from zero through nine on
  the host, starting at three for revision. Use the same 512 primed
  short streams and count all requests as in the read experiment.
  Count probe reads separately. Do not convert logical ticks or
  request counts to real bus costs.

For a driver satisfying the local guarantee, an arrival always leads to
data. A quiet tick either follows a guaranteed poll or uses one of the
nine fixed quiet bits. Averaging over all quiet maps makes the polarity
of a certified signal immaterial. This permits a small resident search.
Check it independently using explicit controller histories.

## Evidence

Run planning at four observations and revision at nine in the RV64
workshop. Cover every arrival map on a slot whose quiet wire is always
low. This slice includes the two earlier failures and their successful
counterparts. Keep it separate from the aggregate over all quiet maps.
Show the first contradiction if there is one. Verify the independent
search, emitted bytes, saved previous request, actual transitions,
eleven-packet continuous stream, C driver events and host replays.
Compare the earlier unsafe driver on the host. Repeat on a fresh boot.

One additional slot signals each arrival except after **three**
consecutive services returning data. Include its failures. A finite
assumption about hidden memory, a reliable reset, control of the
injections, fixed delivery timing and truthful completions are still
supplied. These experiments give no permission to try reads on a
physical device.
